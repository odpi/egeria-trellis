"""P1: "Make it a resource". One folder of a file system becomes a file system of its own (design D-SUB-1..10).

The child is linked to its parent by the generic parent link (``resource_parents``, ``ProjectRegistry.set_resource_parent``),
not by file-system columns, so any kind can be a child later (D-SUB-7).

What the child is:

- **its root** is the parent's root joined with ``parent_locator``, a relative '/'-path. A locator that is absolute, holds
  ``..``, or resolves (through a symlink) outside the parent's root is refused (``clean_locator``, ``child_root``);
- **its reach** is the parent's: the same protocol, host, endpoint, and credential REFERENCE (``credential_ref``). No
  secret is ever copied; the parent row's stored Egeria password, user and asset GUID are not carried (``CARRIED``);
- **its first data** is the parent's newest walk rows under the locator, copied ONCE, re-rooted to the child, with
  ``led_by`` = ``LED_BY_PARENT``, and a survey row (``source`` = ``SOURCE_PARENT_WALK``) holding their counts, so the
  Start card shows counts at once, labelled "from <parent>'s file detail of <date>". The child's own later walk replaces them
  as any walk does. Profiles and matches stay where they are (D-SUB-4);
- **what it inherits:** the disposition ("undecided" when the parent's is "using") and the group. Resources record no
  owner yet (``start_summary._head``: "No resource kind records an owner yet"), so there is no owner to copy; the
  investigation is chosen in the confirm. No schedule is made.

Who may press (the owner-or-curator rule of PR A, ``investigation_rights``): a resource has no owner of its own, so the
parent's owner is the owner of an investigation holding it. The caller must be an admin or curator, or able to
change one of the parent's investigations; and able to change the investigation the child lands in (a new one is
theirs). Registering a file system is also gated as registration is (``_require_registration_right`` in the route).

Known limit until P2: the parent's own content steps still read inside the child's subtree.
"""
from __future__ import annotations

import logging
import os
import posixpath
import re
from datetime import UTC, datetime

log = logging.getLogger(__name__)

KIND = "filesystem"
#: `led_by` on walk rows copied from the parent's file detail ('re' and 'egeria' are the walks' own).
LED_BY_PARENT = "parent_walk"
#: `source` of the survey row that carries those rows' counts.
SOURCE_PARENT_WALK = "parent_walk"

#: The parent's columns the child carries: reach (never a secret: `credential_ref` names a secrets-store entry, and
#: `access_key_id` holds only the key id's tail), the Egeria connection's address, and the group.
CARRIED = ("protocol", "endpoint_url", "region", "bucket", "path_style", "tls_verify", "credential_kind",
           "credential_ref", "access_key_id", "reach_mode", "reach_host", "mount_kind", "copied_at", "lab_no_egeria",
           "egeria_url", "egeria_server", "group_slug", "governance_state")

WORDS = {
    "empty": "Name a folder inside the file system.",
    "absolute": "The folder must be inside the file system: give it relative to the file system's root, not as an absolute path.",
    "dotdot": "The folder must be inside the file system: '..' would leave its root.",
    "escapes": "That folder leads outside the file system's root (a link points elsewhere), so it cannot be part of it.",
    "not_folder": "That path is a file, not a folder.",
    "is_root": "That is the file system's own root, not a folder inside it.",
    "no_parent": "No such file system.",
    "already": "That folder is already a resource of its own: {name}.",
    "registered": "That folder is already registered as a resource: {name}. It is not registered a second time.",
    "sign_in": "Sign in to make a folder a resource of its own.",
    "no_owner": ("This file system is in no investigation, so nobody owns it here: only a member of ResourceExplorerCurators or ResourceExplorerAdmins can "
                 "make part of it a resource."),
    "not_owner": ("Only the owner of an investigation that holds this file system, or a member of ResourceExplorerCurators or ResourceExplorerAdmins, can "
                  "make part of it a resource."),
    "private": ("This file system is only in private investigations, so its part stays private: choose a private "
                "investigation, or a new one."),
    "no_investigation": "Choose the investigation the new resource goes into.",
    "unknown_investigation": "No investigation {slug!r} that you can see.",
}

PRIVATE = "creator-only"


class Refused(Exception):
    """A press refused with words. `status`: 400 (the folder), 403 (who), 404 (what), 409 (already)."""

    def __init__(self, words: str, status: int = 400):
        super().__init__(words)
        self.words, self.status = words, status


# ── the locator ─────────────────────────────────────────────────────────────────────────────────────────────────────

def clean_locator(locator: str) -> str:
    """The locator as stored: '/'-separated, no empty or '.' parts. Refuses absolute paths and '..'."""
    raw = str(locator or "").strip()
    if not raw:
        raise Refused(WORDS["empty"])
    if raw.startswith(("/", "\\", "~")) or re.match(r"^[A-Za-z]:", raw) or "\\" in raw:
        raise Refused(WORDS["absolute"])
    parts = [p for p in raw.split("/") if p not in ("", ".")]
    if any(p == ".." for p in parts):
        raise Refused(WORDS["dotdot"])
    if not parts:
        raise Refused(WORDS["is_root"])
    return "/".join(parts)


def _join(root: str, locator: str) -> str:
    return posixpath.join(root.rstrip("/"), locator) if root else ""


def child_root(parent, locator: str) -> dict:
    """The child's own root fields: `local_mount_point`, `canonical_mount_point` and, for an object store,
    `root_prefix`. Where the parent's root is a folder on this server, the joined path is resolved and must stay under
    the parent's resolved root (a symlink out is refused)."""
    locator = clean_locator(locator)
    mount = _join(getattr(parent, "local_mount_point", "") or "", locator)
    out = {"local_mount_point": mount,
           "canonical_mount_point": _join(getattr(parent, "canonical_mount_point", "") or "", locator),
           "root_prefix": ""}
    if (getattr(parent, "protocol", "local") or "local") == "s3":
        prefix = (getattr(parent, "root_prefix", "") or "").strip("/")
        out["root_prefix"] = f"{prefix}/{locator}" if prefix else locator
        return out
    root = getattr(parent, "local_mount_point", "") or ""
    if root and os.path.isdir(root):
        real_root = os.path.realpath(root)
        real = os.path.realpath(mount)
        if real == real_root:
            raise Refused(WORDS["is_root"])
        if not real.startswith(real_root.rstrip(os.sep) + os.sep):
            raise Refused(WORDS["escapes"])
        if os.path.exists(mount) and not os.path.isdir(mount):
            raise Refused(WORDS["not_folder"])
    return out


# ── who may press ───────────────────────────────────────────────────────────────────────────────────────────────────

def _is_curator(identity) -> bool:
    from resource_explorer.resource_rights import is_curator

    return is_curator(identity)


def _signed_in(identity) -> bool:
    from resource_explorer.resource_rights import signed_in

    return signed_in(identity)


def parent_investigations(registry, parent_slug: str, identity) -> list[dict]:
    """The investigations holding the parent that this caller can see."""
    from resource_explorer.resource_rights import holding_investigations

    return holding_investigations(registry, KIND, parent_slug, identity)


def press_refusal(registry, parent_slug: str, identity) -> str:
    """The words refusing this caller the press on this parent, or "" when they may: ``resource_rights.refusal`` with
    ``every=False`` (the press adds, it removes nothing: any holding investigation the caller can change will do), and
    the press's own words."""
    from resource_explorer.resource_rights import refusal

    return refusal(registry, KIND, parent_slug, identity, action="make part of it a resource", every=False,
                   words={k: WORDS[k] for k in ("sign_in", "no_owner", "not_owner")})


def options(registry, parent_slug: str, locator: str, identity, *, current: str = "") -> dict:
    """What the confirm offers: the default name, and the investigations: the parent's (first; the current one, when it
    holds the parent, is the default), the others this caller may change, and "new". `refusal` says why the press is
    refused ("" when it is not); `private` says a new investigation would be private."""
    from resource_explorer.investigation_rights import change_rights

    parent = registry.get_filesystem(parent_slug)
    if parent is None:
        raise Refused(WORDS["no_parent"], 404)
    loc = clean_locator(locator)
    held = parent_investigations(registry, parent_slug, identity)
    held_slugs = {i["investigation_slug"] for i in held}
    rows = []
    for i in held:
        rows.append({"slug": i["investigation_slug"], "name": i.get("display_name") or i["investigation_slug"],
                     "private": i.get("visibility") == PRIVATE, "parents": True,
                     "writable": change_rights(i, identity)[0]})
    uid = getattr(identity, "user_id", "") or ""
    for i in registry.list_investigations(user_id=uid) if _signed_in(identity) else []:
        if i["slug"] in held_slugs:
            continue
        if change_rights(i, identity)[0]:
            rows.append({"slug": i["slug"], "name": i.get("display_name") or i["slug"],
                         "private": i.get("visibility") == PRIVATE, "parents": False, "writable": True})
    writable = [r for r in rows if r["writable"]]
    default = next((r["slug"] for r in writable if r["slug"] == current and r["parents"]), "") or next(
        (r["slug"] for r in writable if r["parents"]), "")
    return {"name": posixpath.basename(loc), "locator": loc, "investigations": rows, "default": default or "new",
            "private": _parent_private(held), "refusal": press_refusal(registry, parent_slug, identity) or already_words(registry, parent, loc),
            "parent": {"slug": parent.slug, "name": parent.display_name or parent.slug}}


def _parent_private(held: list[dict]) -> bool:
    """The parent is only in private investigations (and in at least one): its part stays private."""
    return bool(held) and all(i.get("visibility") == PRIVATE for i in held)


# ── the press ───────────────────────────────────────────────────────────────────────────────────────────────────────

def _child_slug(registry, parent_slug: str, locator: str) -> str:
    base = re.sub(r"[^a-z0-9]+", "_", f"{parent_slug}_{locator}".lower()).strip("_")[:80] or "sub_resource"
    slug, n = base, 1
    while registry.filesystem_exists(slug):
        n += 1
        slug = f"{base}_{n}"
    return slug


def existing_child(registry, parent_slug: str, locator: str) -> dict | None:
    """The link of the child already made from this folder, or None."""
    loc = clean_locator(locator)
    return next((c for c in registry.list_resource_children(KIND, parent_slug)
                 if c["entity_type"] == KIND and c["parent_locator"] == loc), None)


def _store(fs) -> tuple[str, str]:
    """The object store and bucket a file system is in."""
    return (getattr(fs, "endpoint_url", "") or "").strip().rstrip("/").lower(), (getattr(fs, "bucket", "") or "").strip()


def _locator_in(parent, other) -> str:
    """The folder of `parent` that `other`'s root is, by their recorded paths; "" when it is not inside `parent`.

    Object stores: the same store and bucket, by prefix. Local ones: by the path read on this server, and by the path
    Egeria sees only when both are recorded on one machine. The same path on another machine is another folder."""
    from resource_explorer import folder_links as fl

    def below(inner: tuple, outer: tuple) -> str:
        return "/".join(inner[len(outer):]) if len(inner) > len(outer) and inner[:len(outer)] == outer else ""

    kinds = {(getattr(f, "protocol", "") or "local").strip().lower() for f in (parent, other)}
    if kinds == {"s3"}:
        def prefix(f) -> tuple:
            return tuple(p for p in (getattr(f, "root_prefix", "") or "").split("/") if p)
        return below(prefix(other), prefix(parent)) if _store(parent) == _store(other) else ""
    if kinds != {"local"} or fl.other_machine(parent, other):
        return ""
    top = fl._parts(getattr(parent, "local_mount_point", ""))
    loc = below(fl._parts(getattr(other, "local_mount_point", "")), top) if top else ""
    if not loc and fl._host(parent) and fl._host(parent) == fl._host(other) and fl.canonical_parts(parent):
        loc = below(fl.canonical_parts(other), fl.canonical_parts(parent))
    return loc


def registered_inside(registry, parent) -> list[dict]:
    """The other file systems whose root is a folder of this one, less the ones made from here: [{slug, name, locator,
    part_of}], by folder. `part_of` names the file system one was made from, "" for one registered under its own path.
    Read from the recorded paths only; no disk is looked at."""
    links = {r["entity_slug"]: r["parent_slug"] for r in registry.list_resource_parent_links(KIND)}
    everything = registry.list_filesystems()
    names = {f.slug: f.display_name or f.slug for f in everything}
    out = []
    for f in everything:
        made_from = links.get(f.slug, "")
        if f.slug != parent.slug and made_from != parent.slug and (loc := _locator_in(parent, f)):
            out.append({"slug": f.slug, "name": names[f.slug], "locator": loc,
                        "part_of": names.get(made_from, made_from)})
    return sorted(out, key=lambda r: (r["locator"], r["slug"]))


def _same_on_disk(a: str, b: str, mounts) -> bool:
    """Whether two paths are one folder here, by identity (a link, or a disk that ignores case). Local disks only:
    looking at a folder on a network mount that is gone can hang."""
    from resource_explorer import mount_source

    for path in (a, b):
        held = mount_source.holding(path, mounts) if path.startswith("/") else None
        if held is None or mount_source.Source(fstype=held.fstype).kind != "local":
            return False
    try:
        return os.path.samefile(a, b)
    except OSError:
        return False


def already_words(registry, parent, locator: str) -> str:
    """Why this folder is not made a resource again: it already is one, made from here or registered under its own
    path. "" when it is not."""
    from resource_explorer import folder_links as fl
    from resource_explorer import mount_source

    loc = clean_locator(locator)
    have = existing_child(registry, parent.slug, loc)
    if have:
        got = registry.get_filesystem(have["entity_slug"])
        return WORDS["already"].format(name=got.display_name if got else have["entity_slug"])
    others = [f for f in registry.list_filesystems() if f.slug != parent.slug]
    found = next((f for f in others if _locator_in(parent, f) == loc), None)
    if found is None and fl.is_local(parent):
        mount, mounts = _join(parent.local_mount_point or "", loc), mount_source.read_mounts()
        found = next((f for f in others if mounts and fl.is_local(f) and not fl.other_machine(parent, f)
                      and _same_on_disk(mount, f.local_mount_point or "", mounts)), None)
    return WORDS["registered"].format(name=found.display_name or found.slug) if found else ""


def _choose_investigation(registry, parent_slug: str, choice: dict, identity, name: str) -> dict:
    """The investigation the child goes into: {"mode": "existing", "slug"} or {"mode": "new", "name"}. Refused when
    the caller may not change it, or when the parent is only in private investigations and the choice is shared."""
    from resource_explorer.investigation_rights import change_rights

    held = parent_investigations(registry, parent_slug, identity)
    private = _parent_private(held)
    mode = (choice or {}).get("mode") or ""
    if mode == "new":
        title = str((choice or {}).get("name") or "").strip() or f"{name} (part of {parent_slug})"
        return registry.create_investigation(title, visibility=PRIVATE if private else None,
                                             **({"egeria_binding": "local", "project_classification": ""}
                                                if private else {}))
    if mode != "existing" or not (choice or {}).get("slug"):
        raise Refused(WORDS["no_investigation"])
    inv = registry.get_investigation(choice["slug"])
    if not inv:
        raise Refused(WORDS["unknown_investigation"].format(slug=choice["slug"]), 404)
    allowed, words = change_rights(inv, identity)
    if not allowed:
        raise Refused(words, 403)
    if private and inv.get("visibility") != PRIVATE:
        raise Refused(WORDS["private"], 409)
    return inv


def slice_rows(registry, parent_slug: str, locator: str) -> tuple[str, list[dict]]:
    """(run_id, rows) of the parent's newest walk under `locator`, re-rooted to it. ("", []) when no walk kept rows."""
    runs = registry.list_filesystem_walk_runs(parent_slug)
    if not runs:
        return "", []
    run_id = str(runs[0]["run_id"])
    prefix = f"{locator}/"
    depth = locator.count("/") + 1
    like = prefix.replace("!", "!!").replace("%", "!%").replace("_", "!_") + "%"
    cols = registry._WALK_COLUMNS
    with registry._conn() as conn:
        got = conn.execute(f"SELECT {', '.join(cols)} FROM filesystem_walk_files WHERE filesystem_slug = ? AND "
                           "run_id = ? AND file_path LIKE ? ESCAPE '!' ORDER BY file_path",
                           (registry._normalize_slug(parent_slug), run_id, like)).fetchall()
    rows = []
    for r in got:
        d = dict(r)
        d["file_path"] = d["file_path"][len(prefix):]
        f = d.get("folder_path") or ""
        d["folder_path"] = "" if f == locator else f.removeprefix(prefix)
        d["folder_depth"] = max(0, int(d.get("folder_depth") or 0) - depth)
        rows.append(d)
    return run_id, rows


def in_newest_walk(registry, parent_slug: str, locator: str) -> bool | None:
    """Whether the parent's newest walk has any file under `locator`; None when no walk kept rows."""
    runs = registry.list_filesystem_walk_runs(parent_slug)
    if not runs:
        return None
    like = f"{locator}/".replace("!", "!!").replace("%", "!%").replace("_", "!_") + "%"
    with registry._conn() as conn:
        got = conn.execute("SELECT 1 FROM filesystem_walk_files WHERE filesystem_slug = ? AND run_id = ? AND "
                           "file_path LIKE ? ESCAPE '!' LIMIT 1",
                           (registry._normalize_slug(parent_slug), str(runs[0]["run_id"]), like)).fetchone()
    return got is not None


def promote(registry, parent_slug: str, locator: str, identity, *, name: str = "", investigation: dict | None = None) -> dict:
    """Make the folder at `locator` a file system of its own. Every check is made before anything is written."""
    from resource_explorer.registry import FileSystemEntity

    parent = registry.get_filesystem(parent_slug)
    if parent is None:
        raise Refused(WORDS["no_parent"], 404)
    refusal = press_refusal(registry, parent_slug, identity)
    if refusal:
        raise Refused(refusal, 403)
    loc = clean_locator(locator)
    root = child_root(parent, loc)
    already = already_words(registry, parent, loc)
    if already:
        raise Refused(already, 409)
    name = str(name or "").strip() or posixpath.basename(loc)
    # The investigation is checked (and a new one made) before the child exists: a refusal leaves nothing behind.
    inv = _choose_investigation(registry, parent.slug, investigation or {}, identity, name)
    slug = _child_slug(registry, parent.slug, loc)
    fields = {k: getattr(parent, k) for k in CARRIED if hasattr(parent, k)}
    if root["root_prefix"]:
        fields["root_prefix"] = root["root_prefix"]
    copy_source = getattr(parent, "copy_source", "") or ""
    if copy_source:
        fields["copy_source"] = _join(copy_source, loc)
    registry.register_filesystem(FileSystemEntity(
        slug=slug, display_name=name, local_mount_point=root["local_mount_point"],
        canonical_mount_point=root["canonical_mount_point"],
        description=f"Part of {parent.display_name or parent.slug}: the folder {loc}.", **fields))
    run_id, rows = slice_rows(registry, parent.slug, loc)
    who = getattr(identity, "user_id", "") or ""
    registry.set_resource_parent(KIND, slug, parent_kind=KIND, parent_slug=parent.slug, parent_locator=loc,
                                 from_walk=run_id if rows else "", created_by=who)
    if rows:
        registry.add_filesystem_walk_files(slug, run_id, rows, led_by=LED_BY_PARENT)
        registry.add_filesystem_survey(slug, run_id, {
            "surveyed_at": run_id, "total_files": len(rows),
            "total_size_bytes": sum(int(r.get("size_bytes") or 0) for r in rows),
            "copied_from": {"kind": KIND, "slug": parent.slug, "locator": loc, "walk": run_id}},
            source=SOURCE_PARENT_WALK)
    disp = _inherit_disposition(registry, parent.slug, slug, who)
    ws = registry.get_or_create_working_set(inv["slug"])
    registry.add_working_set_member(ws["slug"], KIND, slug,
                                    membership_rationale=f"part of {parent.display_name or parent.slug}")
    _log(registry, parent, slug, name, loc, len(rows), inv)
    return {"slug": slug, "name": name, "locator": loc, "files": len(rows), "walk": run_id if rows else "",
            "investigation": {"slug": inv["slug"], "name": inv.get("display_name") or inv["slug"]},
            "disposition": disp, "parent": {"slug": parent.slug, "name": parent.display_name or parent.slug}}


def _inherit_disposition(registry, parent_slug: str, slug: str, who: str) -> str:
    """The parent's disposition, "undecided" when the parent's is "using" (a part is not in use because its whole
    is). Nothing recorded when the parent has none."""
    got = registry.get_disposition_for_entity(KIND, parent_slug) or {}
    d = got.get("disposition") or ""
    if not d:
        return "undecided"
    d = "undecided" if d == "using" else d
    registry.set_disposition_for_entity(KIND, slug, d, reason=f"inherited from {parent_slug}", decided_by=who)
    return d


def _log(registry, parent, slug: str, name: str, loc: str, files: int, inv: dict) -> None:
    from resource_explorer.activity_logger import _now
    from resource_explorer.registry import ActivityEntry

    try:
        registry.write_activity(ActivityEntry(
            id=f"sub-resource-{slug}-{datetime.now(UTC).strftime('%Y%m%dT%H%M%S%f')}", ts=_now(), operation="register",
            intent="analysis", entity_type=KIND, entity_slug=slug, entity_name=name,
            entity_location=loc, status="ok",
            summary=f"Made a resource of its own from {parent.display_name or parent.slug}: {loc}",
            detail=f"part of {parent.slug} · {files:,} files from its file detail · investigation {inv['slug']}"))
    except Exception:  # the resource stands; the log line is the record, and its failure is said in the server log
        log.warning("%s: the sub-resource's activity row was not written", slug, exc_info=True)


# ── read back ───────────────────────────────────────────────────────────────────────────────────────────────────────

def children_view(registry, parent_slug: str) -> list[dict]:
    """The parent's children: {slug, name, locator, found}. `found` is False when the folder is not in the parent's
    newest walk ("folder not found in <parent>'s newest walk"), None when no walk kept rows."""
    out = []
    for c in registry.list_resource_children(KIND, parent_slug):
        if c["entity_type"] != KIND:
            continue
        fs = registry.get_filesystem(c["entity_slug"])
        out.append({"slug": c["entity_slug"], "name": (fs.display_name if fs else "") or c["entity_slug"],
                    "locator": c["parent_locator"], "found": in_newest_walk(registry, parent_slug, c["parent_locator"])})
    return out


def from_parent_words(registry, slug: str, surveyed_at: str) -> str:
    """'from <parent>'s file detail' when the child's newest survey is still the copy of its parent's file detail, else ""."""
    link = registry.get_resource_parent(KIND, slug)
    if not link or not link.get("from_walk") or str(surveyed_at or "")[:19] != str(link["from_walk"])[:19]:
        return ""
    p = registry.get_filesystem(link["parent_slug"])
    return f"from {(p.display_name if p else '') or link['parent_slug']}'s file detail"
