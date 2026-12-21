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
from dataclasses import asdict, dataclass, field
from typing import Protocol

# How the inner folder stands in Egeria.
LINKED = "linked"
NOT_LINKED = "not linked"
OTHER_PARENT = "other parent"
SKIPS_A_LEVEL = "skips a level"
UNREADABLE = "could not read"
NOT_KNOWN = "not known"                  # whether both are on the same machine
NOT_IN_EGERIA = "not in Egeria"
HIDDEN = "hidden"

#: RE's record of each entry and link a press made (resource scope events on the inner file system).
RECORD_KIND = "fs_folder_link"

# How a press ended.
DONE = "done"
STOPPED = "stopped"


class NotRecorded(Exception):
    """Egeria was written, but Resource Explorer could not keep its own record of it."""


class FolderGatewayError(Exception):
    """An Egeria call failed or answered in a way that cannot be read. Never the same as "not there"."""


class HiddenParent(FolderGatewayError):
    """Egeria holds a link from this folder to one the person is not shown: neither "linked" nor "not linked"."""


@dataclass(frozen=True)
class Folder:
    """A folder entry in Egeria, as this person is shown it."""

    guid: str
    path: str
    name: str = ""


class FolderGateway(Protocol):
    def visible(self, guid: str) -> bool: ...
    def has_layout(self, guid: str) -> bool: ...
    def layout_results(self, *, folder: str = "", report: str = "") -> set[str]: ...
    def parents(self, guid: str) -> list[Folder]: ...
    def find_folder(self, path: str) -> str: ...
    def qualified_name(self, guid: str) -> str: ...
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


def _host(fs) -> str:
    return str(getattr(fs, "reach_host", "") or "").strip().lower()


def other_machine(a, b) -> bool:
    """Both have a recorded host, and they differ. The same path on another machine is another folder."""
    return bool(_host(a) and _host(b) and _host(a) != _host(b))


def containing(fs, others) -> list:
    """The local file systems whose path contains `fs`, the nearest first; of two with one path, the one recorded on the
    same machine. One recorded on another machine is left out."""
    if not is_local(fs):
        return []
    found = [o for o in others if getattr(o, "slug", None) != fs.slug and is_local(o) and inside(fs, o) and not other_machine(fs, o)]
    return sorted(found, key=lambda o: (len(canonical_parts(o)), bool(_host(fs)) and _host(o) == _host(fs)), reverse=True)


def same_store(outer, inner, *, mounts=None) -> tuple[bool, str]:
    """(True, "") when both are on the same machine, else (False, why it isn't known or that they differ).

    Two recorded hosts decide it. With neither or one recorded, Resource Explorer looks for itself: `inner`'s local path
    and the same folder reached through `outer`'s local path must be one folder on disk, by identity and not by name.
    Only for local disks, from the mount table: looking at a folder on a network mount that is gone can hang."""
    if _host(outer) and _host(inner):
        return (False, "they are recorded on different machines") if other_machine(outer, inner) else (True, "")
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
        except HiddenParent:
            return State(HIDDEN, HIDDEN_LINK_WORDS)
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

@dataclass(frozen=True)
class Step:
    """One line of the list: an entry or a link to add, or ("found") an entry for a folder in between that is already in
    Egeria and will be used. Egeria keeps no host on an entry, so the person is shown which one it is."""

    kind: str                            # "entry" | "link" | "found"
    path: str
    parent: str = ""                     # for a link
    guid: str = ""                       # for a found entry, with its qualified name
    name: str = ""


FOUND = "found"


@dataclass
class Plan:
    steps: list = field(default_factory=list)
    refused: str = ""

    @property
    def adds(self) -> list:
        return [s for s in self.steps if s.kind != FOUND]

    def as_dict(self) -> dict:
        return {"steps": [asdict(s) for s in self.steps], "refused": self.refused}


def hidden_words(path: str) -> str:
    return (f"Egeria may already have an entry for {path} that you can't see, so Resource Explorer won't make a second "
            "one. Ask someone who can see it to link the folders.")


def plan(inner_guid: str, outer_guid: str, paths: list[str], gateway: FolderGateway, *, known=frozenset(),
         elsewhere=frozenset()) -> Plan:
    """What `link` would add, from the outer folder inwards. Writes nothing.

    `known` holds the paths Resource Explorer knows have an entry (its own records, the registered file systems). One of
    those that Egeria doesn't show this person is hidden from them, and is never made again. `elsewhere` holds the GUIDs of
    folders registered on another machine: none of those is ever linked, whichever of these paths it has."""
    if outer_guid in elsewhere:          # two file systems at one path can share the entry found by that path
        return Plan(refused=f"Egeria's entry for {paths[0]} is also the folder of that name on another machine. Nothing is changed.")
    out, parent = Plan(), outer_guid
    for n, path in enumerate(paths[1:], 1):
        try:
            between = n < len(paths) - 1
            guid = gateway.find_folder(path) if between else inner_guid
            if guid in elsewhere:
                return Plan(refused=f"Egeria's entry for {path} is the folder of that name on another machine. Nothing is changed.")
            above = gateway.parents(guid) if guid else []
            if guid and between:
                out.steps.append(Step(FOUND, path, guid=guid, name=gateway.qualified_name(guid)))
        except HiddenParent:
            return Plan(refused=f"Egeria already has {path} inside a folder you can't see. Nothing is changed.")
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
         file_system: str, known=frozenset(), elsewhere=frozenset(), made=lambda step: None) -> Outcome:
    """Add what `agreed` lists: the steps of the `Plan` the person was shown. Anything else needed by now stops the press
    before it writes. `zones` are the inner folder's, for each entry made. `made` is called with each thing as soon as
    it exists, so a record is kept of a press that stops part way. Raises Busy."""
    with _locks_guard:
        lock = _locks.setdefault(outer_guid, threading.Lock())
    if not lock.acquire(blocking=False):
        raise Busy("folders are already being linked under this folder")
    try:
        return _link(inner_guid, outer_guid, paths, gateway, agreed, sorted({z for z in zones or [] if z}), file_system,
                     known, elsewhere, made)
    finally:
        lock.release()


def _link(inner_guid, outer_guid, paths, gateway, agreed, zones, file_system, known, elsewhere, made) -> Outcome:
    now = plan(inner_guid, outer_guid, paths, gateway, known=known, elsewhere=elsewhere)
    if now.refused:
        return Outcome(STOPPED, now.refused)
    if not now.adds:
        return Outcome(DONE, "The folders are already linked. Nothing was added.")
    if set(now.steps) - set(agreed):
        return Outcome(STOPPED, "Egeria has changed since the list you agreed to, so nothing was added. Look at the list again.")
    added: list = []

    def stop(words: str) -> Outcome:
        return Outcome(STOPPED, f"{words} " + (f"Added before that: {_added_words(added)}." if added else "Nothing was added."), added)

    def keep(step: Step, guid: str = "") -> None:
        added.append({"kind": step.kind, "path": step.path, "parent": step.parent, "guid": guid})
        try:
            made(added[-1])
        except Exception as exc:
            raise NotRecorded(f"Resource Explorer could not record what it added ({type(exc).__name__}).") from exc

    guids = {paths[0]: outer_guid, paths[-1]: inner_guid, **{s.path: s.guid for s in now.steps if s.kind == FOUND}}
    try:
        for step in now.adds:
            if step.kind == "entry":
                if gateway.find_folder(step.path):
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
    except NotRecorded as exc:
        return stop(str(exc))
    return Outcome(DONE, f"Linked. Added: {_added_words(added)}.", added)


def _added_words(added: list) -> str:
    return "; ".join(f"an entry for {a['path']}" if a["kind"] == "entry" else f"the link from {a['parent']} to {a['path']}"
                     for a in added)


# ── a file system's card ─────────────────────────────────────────────────────────────────────────────────────────

HIDDEN_WORDS = "This folder is inside another registered one, but whether Egeria links them can't be confirmed for you."
HIDDEN_LINK_WORDS = ("Egeria already has this folder, or one on the way to it, inside a folder you can't see, so whether these "
                     "folders are linked can't be confirmed for you.")
HIDDEN_INSIDE_WORDS = "Another registered folder is inside this one, but whether Egeria links them can't be confirmed for you."


def _name(fs) -> str:
    return fs.display_name or fs.slug


def _guid(fs) -> str:
    return (getattr(fs, "egeria_asset_guid", "") or "").strip()


def pair_state(inner, outer, gateway: FolderGateway, *, mounts=None, seen_from=None) -> State:
    """How `inner` stands to the folder it is inside, for the card of `seen_from` (one of the two). The other one is
    named only when Egeria shows it to this person."""
    other = outer if seen_from is None or seen_from.slug == inner.slug else inner
    if not _guid(other):
        return State(NOT_IN_EGERIA, f"{_name(inner)} is inside {_name(outer)} by its path, but {_name(other)} has no entry in "
                                    "Egeria yet. Attach its root folder first.")
    try:
        if not gateway.visible(_guid(other)):
            return State(HIDDEN, HIDDEN_WORDS if other is outer else HIDDEN_INSIDE_WORDS)
    except FolderGatewayError as exc:
        return State(UNREADABLE, f"The links couldn't be read: {exc}")
    same, why = same_store(outer, inner, mounts=mounts)
    if not same:
        return State(NOT_KNOWN, f"{_name(inner)} is inside {_name(outer)} by its path, but Resource Explorer can't tell "
                                f"whether they are on the same machine ({why}), so it won't link them.")
    return chain_state(_guid(inner), _guid(outer), levels(inner, outer), gateway, outer_name=_name(outer))


def neighbours(registry, fs) -> tuple[object | None, list]:
    """(the nearest registered folder that contains `fs`, the folders whose nearest one is `fs`)."""
    others = registry.list_filesystems()
    above = containing(fs, others)
    below = [o for o in others if o.slug != fs.slug and (near := containing(o, others)) and near[0].slug == fs.slug]
    return (above[0] if above else None), sorted(below, key=lambda o: canonical_parts(o))


def known_entries(registry) -> set[str]:
    """The paths Resource Explorer knows have a folder entry in Egeria: those it made, and the registered folders."""
    found = {_path(canonical_parts(o)) for o in registry.list_filesystems() if is_local(o) and _guid(o) and canonical_parts(o)}
    return found | set(registry.locators_recorded(RECORD_KIND, "entry"))


def registered_elsewhere(registry, fs) -> set[str]:
    """The Egeria GUIDs of the folders registered on another machine than `fs`."""
    return {_guid(o) for o in registry.list_filesystems() if other_machine(fs, o)} - {""}


def nested_checks(registry, fs, gateway: FolderGateway, report_guid: str) -> dict:
    """The registered folders inside `fs` that have a layout, each with whether that survey of `fs` checked it: whether
    one of the folder's own layout results is in the report. A folder this person can't see is counted, not named."""
    rows, hidden = [], 0
    inside_it = [o for o in registry.list_filesystems() if o.slug != fs.slug and _guid(o)
                 and any(c.slug == fs.slug for c in containing(o, [fs]))]
    reported = gateway.layout_results(report=report_guid) if inside_it else set()
    for o in sorted(inside_it, key=canonical_parts):
        if not gateway.visible(_guid(o)):
            hidden += 1
        elif gateway.has_layout(_guid(o)):
            checked = bool(gateway.layout_results(folder=_guid(o)) & reported)
            rows.append({"slug": o.slug, "name": _name(o), "checked": checked,
                         "words": "checked in this survey" if checked else "not checked"})
    return {"folders": rows, "hidden": hidden}


# ── the gateway over pyegeria ────────────────────────────────────────────────────────────────────────────────────

def _text(element: dict, name: str) -> str:
    """One property of a raw metadata element (`elementProperties`) or of a typed one (`properties`)."""
    raw = element.get("elementProperties") or {}
    value = (raw.get("propertiesAsStrings") or {}).get(name)
    if value is None:
        value = ((raw.get("propertyValueMap") or {}).get(name) or {}).get("primitiveValue")
    if value is None:
        value = (element.get("properties") or {}).get(name)
    return str(value or "")


class PyegeriaFolderGateway:
    """Every read and write as the person pressing. `link_once` makes each link, so none is ever made twice."""

    #: FolderHierarchy: the containing folder is at end 1, the folder inside it at end 2.
    INNER_END = 2
    TYPE = "FileFolder"
    PAGE = 100
    MAX_PAGES = 200

    def __init__(self, clients):
        from pyegeria import AssetMaker, AutomatedCuration, MetadataExpert
        from pyegeria.omvs.data_discovery import DataDiscovery
        from pyegeria.omvs.schema_maker import SchemaMaker

        self._expert, self._assets = clients.of(MetadataExpert), clients.of(AssetMaker)
        self._curation, self._discovery = clients.of(AutomatedCuration), clients.of(DataDiscovery)
        self._schema = clients.of(SchemaMaker)

    @staticmethod
    def _call(what: str, fn, *args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except Exception as exc:
            raise FolderGatewayError(f"{what}: {' '.join(str(exc).split())[:300] or type(exc).__name__}") from exc

    def visible(self, guid: str) -> bool:
        from resource_explorer.egeria_absence import ABSENT, is_absent

        try:
            answer = self._expert.get_metadata_element_by_guid(guid)
        except Exception as exc:
            if is_absent(exc) == ABSENT or "Unauthorized" in type(exc).__name__ or "UserNotAuthorized" in str(exc):
                return False
            raise FolderGatewayError(f"read a folder: {' '.join(str(exc).split())[:300]}") from exc
        if isinstance(answer, dict) and str(answer.get("elementGUID") or (answer.get("elementHeader") or {}).get("guid") or "") == guid:
            return True
        if is_absent(answer) == ABSENT:
            return False
        raise FolderGatewayError("read a folder: an answer that does not name it")

    def has_layout(self, guid: str) -> bool:
        """A layout in either model: the DirectorySchemaType pyegeria's `get_folder_layout` finds, or (Egeria's 0583
        model, which `get_folder_layout` does not read) a LayoutStandardRule governing the folder that is bound to a
        folder layout specification by DataFolderLayoutDefinition."""
        if self._call("read a folder's layout", self._schema.get_folder_layout, guid) is not None:
            return True
        return bool(self._call("read a folder's layout specification", self.specifications_of, guid))

    def specifications_of(self, folder_guid: str) -> list[dict]:
        """The folder layout specifications bound to the rules governing this folder: [{rule, specification}] by
        qualified name. Empty on an Egeria without the 0583 model."""
        from pyegeria.core import directory_layout as dl
        from pyegeria.core import egeria_layout_names as names
        from pyegeria.core.async_runner import run_sync
        from pyegeria.core.egeria_layout_gate import async_specification_types_status

        async def read() -> list[dict]:
            if await async_specification_types_status(self._schema) is not True:
                return []
            out = []
            for rule in await dl.async_related(self._schema, folder_guid, names.GOVERNED_BY, start_at_end=0):
                if not dl.is_type(rule, names.LAYOUT_STANDARD_RULE):
                    continue
                for spec in await dl.async_related(self._schema, dl.element_guid(rule),
                                                   names.DATA_FOLDER_LAYOUT_DEFINITION):
                    if dl.is_type(spec, names.DATA_FOLDER_LAYOUT_SPECIFICATION):
                        out.append({"rule": str(dl.element_properties(rule).get("qualifiedName") or ""),
                                    "specification": str(dl.element_properties(spec).get("qualifiedName") or "")})
            return out

        return run_sync(read())

    def layout_results(self, *, folder: str = "", report: str = "") -> set[str]:
        """The GUIDs of a folder's own layout results, or of those in one survey report. A short page is not the end: Egeria
        pages first and leaves out what this person can't see after. Two empty pages in a row are."""
        found: set[str] = set()
        empty = 0
        for n in range(self.MAX_PAGES):
            kwargs = {"survey_report_guid": report} if report else {}
            page = self._call("read the layout results", self._discovery.get_layout_conformance, folder or None,
                              start_from=n * self.PAGE, page_size=self.PAGE, **kwargs)
            if not isinstance(page, list):
                raise FolderGatewayError("read the layout results: an answer that is not a list")
            found |= {str(a.get("guid") or "") for a in page} - {""}
            empty = 0 if page else empty + 1
            if empty == 2:
                return found
        raise FolderGatewayError("read the layout results: the end of the list was not reached")

    def parents(self, guid: str) -> list[Folder]:
        from resource_explorer.egeria_link_once import (
            Unreadable,
            _entry_element_guid,
            related_entries,
        )

        hidden: list[bool] = []
        try:
            entries = related_entries(self._expert, "FolderHierarchy", guid, self.INNER_END, on_filtered=lambda: hidden.append(True))
        except Unreadable as exc:
            raise FolderGatewayError(f"read the folder links: {exc}") from exc
        if hidden:
            raise HiddenParent("the folder is linked to one you can't see")
        out: dict[str, Folder] = {}
        for e in entries:
            far = e.get("element") or e.get("relatedElement") or {}
            parent = _entry_element_guid(e)
            if not parent:
                raise FolderGatewayError("read the folder links: a link without the folder it leads to")
            out[parent] = Folder(parent, _text(far, "pathName"), _text(far, "displayName"))
        return list(out.values())

    def find_folder(self, path: str) -> str:
        from resource_explorer.egeria_lookup import guid_by_exact_value

        return self._call(f"look up {path}", guid_by_exact_value, self._expert, path, property_name="pathName",
                          type_name=self.TYPE) or ""

    def qualified_name(self, guid: str) -> str:
        element = self._call("read a folder", self._expert.get_metadata_element_by_guid, guid)
        name = _text(element, "qualifiedName") if isinstance(element, dict) else ""
        if not name:
            raise FolderGatewayError("read a folder: an answer without its qualified name")
        return name

    def create_folder(self, path: str, *, name: str, file_system: str, zones: list[str]) -> str:
        from resource_explorer.egeria_identity import zone_membership_initial_classification
        from resource_explorer.egeria_ids import is_guid_reference

        guid = self._call(f"make an entry for {path}", self._curation.create_folder_element_from_template, path, name,
                          file_system, description="A folder on the way to a folder with its own layout.", version="1.0",
                          initial_classifications=zone_membership_initial_classification(zones) if zones else None)
        if not is_guid_reference(guid):
            raise FolderGatewayError(f"make an entry for {path}: Egeria returned no GUID")
        return guid

    def link(self, parent_guid: str, child_guid: str) -> None:
        from resource_explorer.egeria_link_once import link_once

        out = link_once(self._expert, relationship_type="FolderHierarchy", read_guid=child_guid, read_end=self.INNER_END,
                        far_guid=parent_guid, what="a folder to the one inside it",
                        create=lambda: self._assets.link_folder_hierarchy(parent_guid, child_guid))
        if not out.linked:
            raise FolderGatewayError(out.error or out.outcome)

    def zones_of(self, guid: str) -> list[str]:
        from resource_explorer.zone_access import AccessUnreadable, EgeriaAccessReader

        try:
            return list(EgeriaAccessReader().element(guid).zones or [])
        except AccessUnreadable as exc:
            raise FolderGatewayError(f"read the zones of the new entry: {exc}") from exc


def egeria_gateway() -> PyegeriaFolderGateway:
    """The gateway as the signed-in person."""
    from resource_explorer.egeria_clients import current_principal, egeria_client

    return PyegeriaFolderGateway(egeria_client(current_principal(), purpose="folder links"))
