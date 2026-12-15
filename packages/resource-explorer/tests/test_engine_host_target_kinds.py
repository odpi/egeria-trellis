"""The kind of each engine action's target, resolved in one place for databases, repositories and file systems.

A file system was not looked up for privacy, so an action on a private one was claimed and completed, and Egeria was told
what it is registered as. A private target of any kind is now left unclaimed and nothing is written."""
from __future__ import annotations

import json

import pytest

from resource_explorer.registry import DatabaseEntity, FileSystemEntity, Project
from tests.test_engine_host_e4 import (  # noqa: F401 - fixtures and helpers reused
    DB_GUID,
    UNKNOWN_GUID,
    _daemon_user,
    _restart,
    _rows_raw,
    _run_queue_once,
    _sweep,
    egeria,
    no_connection,
    reg,
)

GUID = "0a1b2c3d-0000-4000-8000-0000000000a7"
KINDS = ["database", "repo", "filesystem"]
DB_STEP = "re-db-derived"
REPO_STEP = "re-repo-arch-coupling"


def _register(reg, kind: str, slug: str, guid: str = GUID) -> None:
    if kind == "database":
        reg.register_database(DatabaseEntity(slug=slug, display_name=slug, db_type="postgresql", host="h", port=5432,
                                             database_name=slug, egeria_asset_guid=guid))
    elif kind == "repo":
        reg.add(Project(slug=slug, display_name=slug, github_url=f"https://github.com/a/{slug}", egeria_asset_guid=guid))
    else:
        reg.register_filesystem(FileSystemEntity(slug=slug, display_name=slug, local_mount_point="/tmp",
                                                 egeria_asset_guid=guid))


def _make_private(reg, kind: str, slug: str) -> None:
    from resource_explorer.a2a_auth import CallerIdentity, current_caller

    reset = current_caller.set(CallerIdentity(user_id="alice", egeria_token=None, auth_source="app-jwt"))
    try:
        inv = reg.create_investigation("Alice's own", project_classification="PersonalProject")
        reg.add_working_set_member(reg.get_or_create_working_set(inv["slug"])["slug"], kind, slug)
    finally:
        current_caller.reset(reset)
    assert reg.private_owner_for_entity(kind, slug) == "alice"


def _writes(egeria) -> list[str]:
    reads = ("get_", "find_", "list_")
    return [method for _cls, method, _who in egeria.calls if not method.startswith(reads)]


def _done(egeria, guid: str) -> dict:
    return egeria.actions[guid]["completion"]


# ── a private target of any kind ────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("request_type", [DB_STEP, REPO_STEP])
@pytest.mark.parametrize("kind", KINDS)
def test_a_private_target_stays_unclaimed_and_nothing_is_written(reg, egeria, kind, request_type):
    _register(reg, kind, "alice_thing")
    _make_private(reg, kind, "alice_thing")
    egeria.add_action("ea-priv", request_type=request_type, target=GUID)
    swept = _sweep(reg)
    assert swept.claimed == [] and swept.skipped.get("private_target") == ["ea-priv"]
    assert egeria.actions["ea-priv"]["processingEngineUserId"] is None
    assert _writes(egeria) == [] and _rows_raw(reg) == []


@pytest.mark.parametrize("kind", KINDS)
def test_a_private_target_beside_a_public_one_stays_unclaimed(reg, egeria, kind):
    _register(reg, kind, "alice_thing")
    _make_private(reg, kind, "alice_thing")
    egeria.add_action("ea-mixed", target=[DB_GUID, GUID])
    assert _sweep(reg).skipped.get("private_target") == ["ea-mixed"]
    assert _writes(egeria) == []


@pytest.mark.parametrize("public, private", [("database", "filesystem"), ("repo", "filesystem"), ("filesystem", "filesystem"),
                                             ("database", "database")])
def test_every_resource_registered_with_the_asset_is_asked(reg, egeria, public, private):
    """Two registrations of one asset: the public one, first by name, does not speak for the private one."""
    _register(reg, public, "a_public")
    _register(reg, private, "z_private")
    _make_private(reg, private, "z_private")
    egeria.add_action("ea-two", target=GUID)
    assert _sweep(reg).skipped.get("private_target") == ["ea-two"]
    assert _writes(egeria) == []


def test_a_file_system_that_went_private_after_the_claim_is_completed_once(reg, egeria):
    _register(reg, "filesystem", "alice_thing")
    _make_private(reg, "filesystem", "alice_thing")
    egeria.add_action("ea-went", status="ACTIVATING", claimed_by=_daemon_user(), target=GUID)
    assert _restart(reg).completed == ["ea-went"]
    done = _done(egeria, "ea-went")
    assert done["guards"] == ["survey-invalid"] and "now private to its owner" in done["message"]
    assert "filesystem" not in done["message"] and "file system" not in done["message"]


# ── a step given the wrong kind ─────────────────────────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("request_type, kind, words", [
    (DB_STEP, "filesystem", "not a database registered in Resource Explorer (it is registered as a filesystem)"),
    (DB_STEP, "repo", "not a database registered in Resource Explorer (it is registered as a repo)"),
    (REPO_STEP, "filesystem", "not a repository registered in Resource Explorer (it is registered as a filesystem)"),
    (REPO_STEP, "database", "not a repository registered in Resource Explorer (it is registered as a database)"),
])
def test_a_step_given_the_wrong_kind_names_the_kind_it_needs(reg, egeria, no_connection, request_type, kind, words):
    _register(reg, kind, "thing")
    egeria.add_action("ea-wrong", request_type=request_type, target=GUID)
    assert _sweep(reg).claimed == ["ea-wrong"]
    _run_queue_once(reg)
    done = _done(egeria, "ea-wrong")
    assert done["guards"] == ["survey-invalid"] and f"{GUID}: {words}" in done["message"], done["message"]


def test_a_repository_step_on_a_repository_keeps_its_own_reason(reg, egeria, no_connection):
    _register(reg, "repo", "thing")
    egeria.add_action("ea-repo", request_type=REPO_STEP, target=GUID)
    _sweep(reg)
    _run_queue_once(reg)
    message = _done(egeria, "ea-repo")["message"]
    assert "repository step repo_arch_coupling" in message and "not a repository" not in message


def test_an_unregistered_target_says_so(reg, egeria, no_connection):
    egeria.add_action("ea-unknown", target=UNKNOWN_GUID)
    _sweep(reg)
    _run_queue_once(reg)
    assert f"{UNKNOWN_GUID}: not registered in Resource Explorer" in _done(egeria, "ea-unknown")["message"]


# ── the run row carries the kind ────────────────────────────────────────────────────────────────────────────────────

def test_the_run_row_says_which_kind_the_step_needs(reg, egeria):
    _register(reg, "repo", "thing")
    egeria.add_action("ea-db")
    egeria.add_action("ea-repo", request_type=REPO_STEP, target=GUID)
    _sweep(reg)
    rows = {t["engine_action_guid"]: t for t in (json.loads(r["target"]) if isinstance(r["target"], str) else r["target"]
                                                 for r in _rows_raw(reg))}
    assert (rows["ea-db"]["entity_type"], rows["ea-db"]["asset_guid"]) == ("database", DB_GUID) and rows["ea-db"]["slug"]
    assert (rows["ea-repo"]["entity_type"], rows["ea-repo"]["slug"]) == ("repo", "")


def test_the_registry_answers_every_kind_databases_first(reg):
    for kind, slug in (("filesystem", "c"), ("repo", "b"), ("database", "a")):
        _register(reg, kind, slug)
    assert reg.resources_for_asset_guid(f" {GUID} ") == [("database", "a"), ("repo", "b"), ("filesystem", "c")]
    assert reg.resources_for_asset_guid("") == [] == reg.resources_for_asset_guid(UNKNOWN_GUID)
