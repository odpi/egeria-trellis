"""Link a file system's root folder in Egeria to the registered folder it is inside (FolderHierarchy).

Egeria's survey of a folder also checks the folders inside it that have a layout, but only where they are joined by
FolderHierarchy links, one per level: it looks for each linked folder by the last part of its path, directly inside its
parent (`LayoutStandardReader.getNestedFolders`). A missing link, or one that skips a level, leaves the inner folder out
of the survey with no error. This module finds the nesting from the paths, reads the links, and adds what is missing.

Reading never writes. `link` runs on a person's press only. It works from the outer folder inwards; each entry and link
is found before it is made and read back after, and the first failure stops it and says what exists. Nothing is ever
removed, and a folder that already has another parent is left alone.

Everything that talks to Egeria goes through a `FolderGateway`, so the logic is tested with no Egeria.
"""
from __future__ import annotations

import os
import threading
from dataclasses import dataclass, field
from typing import Protocol

# How the inner folder stands in Egeria.
LINKED = "linked"
NOT_LINKED = "not linked"
OTHER_PARENT = "other parent"
SKIPS_A_LEVEL = "skips a level"
UNREADABLE = "could not read"
NOT_KNOWN = "not known"                  # whether both are on the same machine

# How a press ended.
DONE = "done"
STOPPED = "stopped"


class FolderGatewayError(Exception):
    """An Egeria call failed or answered in a way that cannot be read. Never the same as "not there"."""


@dataclass(frozen=True)
class Folder:
    """A folder entry in Egeria, as this person is shown it."""

    guid: str
    path: str
    name: str = ""


class FolderGateway(Protocol):
    def parents(self, guid: str) -> list[Folder]: ...
    def find_folder(self, path: str) -> str: ...
    def create_folder(self, path: str, *, name: str, file_system: str, zones: list[str]) -> str: ...
    def link(self, parent_guid: str, child_guid: str) -> None: ...
    def zones_of(self, guid: str) -> list[str]: ...


# ── the nesting, from the paths ──────────────────────────────────────────────────────────────────────────────────

def _parts(path: str) -> tuple[str, ...]:
    """The whole components of an absolute path; () for anything else, so it is never compared."""
    path = str(path or "").strip()
    if not path.startswith("/"):
        return ()
    parts = tuple(p for p in path.split("/") if p)
    return () if any(p in (".", "..") for p in parts) else parts


def canonical_parts(fs) -> tuple[str, ...]:
    """The path Egeria sees. A file system with none recorded is not compared: its local path may be another one there."""
    return _parts(getattr(fs, "canonical_mount_point", ""))


def is_local(fs) -> bool:
    return str(getattr(fs, "protocol", "") or "local") == "local"


def inside(inner, outer) -> tuple[str, ...]:
    """The path parts from `outer` down to `inner`, by whole components; () when `inner` is not inside `outer`."""
    i, o = canonical_parts(inner), canonical_parts(outer)
    return i[len(o):] if o and len(i) > len(o) and i[:len(o)] == o else ()


def containing(fs, others) -> list:
    """The local file systems whose path contains `fs`, the nearest first."""
    if not is_local(fs):
        return []
    found = [o for o in others if getattr(o, "slug", None) != fs.slug and is_local(o) and inside(fs, o)]
    return sorted(found, key=lambda o: len(canonical_parts(o)), reverse=True)


def same_store(outer, inner, *, mounts=None) -> tuple[bool, str]:
    """(True, "") when both are on the same machine, else (False, why it isn't known or that they differ).

    Two recorded hosts decide it. With neither or one recorded, Resource Explorer looks for itself: `inner`'s local path
    and the same folder reached through `outer`'s local path must be one folder on disk, by identity and not by name.
    Only for local disks, from the mount table: looking at a folder on a network mount that is gone can hang."""
    hosts = [str(getattr(fs, "reach_host", "") or "").strip().lower() for fs in (outer, inner)]
    if all(hosts):
        return (True, "") if hosts[0] == hosts[1] else (False, "they are recorded on different machines")
    from resource_explorer import mount_source

    mounts = mount_source.read_mounts() if mounts is None else mounts
    if not mounts:
        return False, "this machine's list of mounts could not be read"
    down = inside(inner, outer)
    direct = _parts(getattr(inner, "local_mount_point", ""))
    top = _parts(getattr(outer, "local_mount_point", ""))
    if not (down and direct and top):
        return False, "a path is missing"
    direct_path, top_path = "/" + "/".join(direct), "/" + "/".join(top)
    through = os.path.join(top_path, *down)
    for path in (direct_path, top_path, through):
        held = mount_source.holding(path, mounts)
        if held is None or mount_source.Source(fstype=held.fstype).kind != "local":
            return False, "one of them is not on a local disk here"
    try:
        if not (os.path.isdir(direct_path) and os.path.isdir(through)):
            return False, "Resource Explorer cannot see both folders here"
        if not os.path.samefile(direct_path, through):
            return False, "they are not the same folder on this machine"
        at = top_path
        for name in down:                # a disk that ignores case finds "Data" for "data"; Egeria's may not
            if name not in os.listdir(at):
                return False, "the folder names on disk are written differently"
            at = os.path.join(at, name)
    except OSError as exc:
        return False, f"Resource Explorer could not look at the folders ({type(exc).__name__})"
    return True, ""


# ── the links, as Egeria shows them ──────────────────────────────────────────────────────────────────────────────

@dataclass
class State:
    state: str
    words: str
    #: The folders between the two, outer first: paths, for the list shown before a press.
    between: list = field(default_factory=list)

    def as_dict(self) -> dict:
        return {"state": self.state, "words": self.words, "between": self.between}


def _path(parts) -> str:
    return "/" + "/".join(parts)


def levels(inner, outer) -> list[str]:
    """The path of every folder from `outer` down to `inner`, both included."""
    top, down = canonical_parts(outer), inside(inner, outer)
    return [_path(top + down[:n]) for n in range(len(down) + 1)]


def chain_state(inner_guid: str, outer_guid: str, paths: list[str], gateway: FolderGateway, *,
                outer_name: str) -> State:
    """Whether Egeria links `inner_guid` up to `outer_guid`, one level at a time along `paths` (outer first).

    What isn't shown is never called missing: Egeria leaves out a folder this person cannot see, so "no link" says what
    Egeria shows. A read that fails is "could not read", never "not linked"."""
    between, at, wanted = paths[1:-1], inner_guid, list(reversed(paths[:-1]))
    for n, path in enumerate(wanted):
        last = n == len(wanted) - 1
        try:
            above = gateway.parents(at)
        except FolderGatewayError as exc:
            return State(UNREADABLE, f"The links couldn't be read: {exc}", between)
        if not above:
            return State(NOT_LINKED, f"Inside {outer_name} by its path, but Egeria shows no link between them, so a "
                                     f"survey of {outer_name} may not check this folder.", between)
        match = [f for f in above if (f.guid == outer_guid if last else _parts(f.path) == _parts(path))]
        if len(above) > 1 or not match:
            other = next((f for f in above if f not in match), above[0])
            skips = len(above) == 1 and (other.guid == outer_guid or _parts(other.path) in [_parts(p) for p in wanted[n + 1:]])
            if skips:
                return State(SKIPS_A_LEVEL, f"Linked in Egeria to {other.name or other.path}, past a folder in between. "
                                            "Egeria's survey looks one level at a time, so it won't find this folder. "
                                            "Nothing is changed here: that link has to be corrected in Egeria.", between)
            return State(OTHER_PARENT, f"Egeria already has {paths[len(paths) - 1 - n]} inside "
                                       f"{other.name or other.path or 'another folder'}. Nothing is changed.", between)
        at = match[0].guid
    return State(LINKED, f"Inside {outer_name}. A survey of {outer_name} also checks this folder, if it has a layout.", between)


# ── the plan, shown before anything is written ───────────────────────────────────────────────────────────────────

@dataclass
class Step:
    kind: str                            # "entry" | "link"
    path: str
    parent: str = ""                     # for a link


@dataclass
class Plan:
    steps: list = field(default_factory=list)
    refused: str = ""

    def as_dict(self) -> dict:
        return {"steps": [{"kind": s.kind, "path": s.path, "parent": s.parent} for s in self.steps], "refused": self.refused}


def hidden_words(path: str) -> str:
    return (f"Egeria may already have an entry for {path} that you can't see, so Resource Explorer won't make a second "
            "one. Ask someone who can see it to link the folders.")


def plan(inner_guid: str, outer_guid: str, paths: list[str], gateway: FolderGateway, *, known=frozenset()) -> Plan:
    """What `link` would add, from the outer folder inwards. Writes nothing.

    `known` holds the paths Resource Explorer knows have an entry (its own records, the registered file systems). One of
    those that Egeria doesn't show this person is hidden from them, and is never made again."""
    out, parent = Plan(), outer_guid
    for n, path in enumerate(paths[1:], 1):
        try:
            guid = inner_guid if n == len(paths) - 1 else gateway.find_folder(path)
            above = gateway.parents(guid) if guid else []
        except FolderGatewayError as exc:
            return Plan(refused=f"Egeria couldn't be read for {path}: {exc}")
        if not guid:
            if path in known:
                return Plan(refused=hidden_words(path))
            out.steps.append(Step("entry", path))
        elif above and (not parent or [f.guid for f in above] != [parent]):
            return Plan(refused=f"Egeria already has {path} inside {above[0].name or above[0].path or 'another folder'}. "
                                "Nothing is changed.")
        if not above:
            out.steps.append(Step("link", path, parent=paths[n - 1]))
        parent = guid                    # "" for an entry not made yet: nothing can be linked to it already
    return out


# ── the press ────────────────────────────────────────────────────────────────────────────────────────────────────

class Busy(Exception):
    """Another press is linking folders under the same outer folder in this Resource Explorer."""


_locks: dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()


@dataclass
class Outcome:
    state: str
    words: str
    added: list = field(default_factory=list)            # {"kind", "path", "parent", "guid"}: what this press made

    def as_dict(self) -> dict:
        return {"state": self.state, "words": self.words, "added": self.added}


def _zone_words(zones) -> str:
    return ", ".join(sorted({z for z in zones or [] if z})) or "no zones"


def link(inner_guid: str, outer_guid: str, paths: list[str], gateway: FolderGateway, *, agreed: list, zones: list[str],
         file_system: str, known=frozenset(), made=lambda step: None) -> Outcome:
    """Add what `agreed` lists: the steps of the `Plan` the person was shown. Anything else needed by now stops the press
    before it writes. `zones` are the inner folder's, for each entry made. `made` is called with each thing as soon as
    it exists, so a record is kept of a press that stops part way. Raises Busy."""
    with _locks_guard:
        lock = _locks.setdefault(outer_guid, threading.Lock())
    if not lock.acquire(blocking=False):
        raise Busy("folders are already being linked under this folder")
    try:
        return _link(inner_guid, outer_guid, paths, gateway, agreed, sorted({z for z in zones or [] if z}), file_system,
                     known, made)
    finally:
        lock.release()


def _link(inner_guid, outer_guid, paths, gateway, agreed, zones, file_system, known, made) -> Outcome:
    now = plan(inner_guid, outer_guid, paths, gateway, known=known)
    if now.refused:
        return Outcome(STOPPED, now.refused)
    if not now.steps:
        return Outcome(DONE, "The folders are already linked. Nothing was added.")
    shown = {(s.kind, s.path, s.parent) for s in agreed}
    if any((s.kind, s.path, s.parent) not in shown for s in now.steps):
        return Outcome(STOPPED, "More is needed now than the list you agreed to, so nothing was added. Look at the list again.")
    added: list = []

    def stop(words: str) -> Outcome:
        return Outcome(STOPPED, f"{words} " + (f"Added before that: {_added_words(added)}." if added else "Nothing was added."), added)

    def keep(step: Step, guid: str = "") -> None:
        added.append({"kind": step.kind, "path": step.path, "parent": step.parent, "guid": guid})
        made(added[-1])

    guids = {paths[0]: outer_guid, paths[-1]: inner_guid}
    try:
        for path in paths[1:-1]:
            guids[path] = gateway.find_folder(path)
        for step in now.steps:
            if step.kind == "entry":
                if guids[step.path]:
                    return stop(f"Egeria has an entry for {step.path} that wasn't there a moment ago. Look at the list again.")
                guid = gateway.create_folder(step.path, name=step.path.rsplit("/", 1)[-1], file_system=file_system, zones=zones)
                guids[step.path] = guid
                keep(step, guid)
                got = sorted({z for z in gateway.zones_of(guid) if z})
                if got != zones:
                    return stop(f"The entry for {step.path} was made with {_zone_words(got)}, not {_zone_words(zones)} as asked. "
                                "Ask an Egeria administrator to correct it before linking again.")
                if gateway.find_folder(step.path) != guid:
                    return stop(f"The entry made for {step.path} could not be read back.")
            else:
                gateway.link(guids[step.parent], guids[step.path])
                keep(step)
                if [f.guid for f in gateway.parents(guids[step.path])] != [guids[step.parent]]:
                    return stop(f"The link from {step.parent} to {step.path} could not be read back.")
    except FolderGatewayError as exc:
        return stop(f"Egeria refused or could not be read: {exc}.")
    return Outcome(DONE, f"Linked. Added: {_added_words(added)}.", added)


def _added_words(added: list) -> str:
    return "; ".join(f"an entry for {a['path']}" if a["kind"] == "entry" else f"the link from {a['parent']} to {a['path']}"
                     for a in added)
