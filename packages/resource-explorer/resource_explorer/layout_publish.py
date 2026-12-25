"""Publish a layout profile to Egeria and bind it to a file system's root folder (RE layout L4).

The plan: Step 0 (STEP0-RE-LAYOUT-L4-PUBLISH-AND-BIND-2026-12-10) and its three amendments; the project owner's
decisions of 2026-12-10, "Per zone set", then "Yes, send it as a Step 0 amendment" (shared layout, rule per zone set).

What is written, once only, found by qualified name before anything is created:
- **the layout:** one DirectorySchemaType and its PathSegmentAttributes per profile + version + configuration
  (`config_sha256[:8]`), made from the profile with pyegeria's `profile_to_template` (never a copy of it), shared by
  every folder. Its zones are the PROFILE's visibility, always passed explicitly: none for a shipped or trellis
  profile, `LAYOUT_PROFILES_ZONES` for the install's own. "No zones" is an explicit empty list, never a zone named
  "public": a named zone with no security control grants no one, the survey engine included.
- **the rule:** one LayoutStandardRule per layout + mode + the folder's zone-set hash, with the folder's zones
  (explicit, empty included), ImplementedBy the layout (checked from the rule's own side: `get_directory_layout`
  returns only one rule).
- **the binding:** GovernedBy from the file system's root FileFolder (the one RE attached) to the rule.

Withdraw detaches this folder's GovernedBy and sets the rule DEPRECATED only when no folder is left on it. Nothing is
ever purged. Nothing here runs on page load or from a survey: only on the person's press. Only the layout's patterns go
to Egeria, never a walked path.

**On an Egeria with folder layout specifications (model 0583) the old layout above is never written.** `publish`
asks first (`has_specification`); there the rule is the same kind of LayoutStandardRule (its name has "spec" where the
configuration hash was), the profile and each base it extends with checks of its own are published with pyegeria's
`publish_specification` (`DataFolderLayoutSpecification::<profile id>::<version>`, bound to the rule with
DataFolderLayoutDefinition, found before anything is created), and the folder's GovernedBy is made as before. The
profile's zones go to the specification, the folder's to the rule, always explicitly (pyegeria 6.3.16's `zones`). An
Egeria that cannot say which model it has gets nothing.

Everything that talks to Egeria goes through a `LayoutGateway`, so the logic is tested with no Egeria.
"""
from __future__ import annotations

import hashlib
import logging
import re
import threading
from dataclasses import dataclass, field
from typing import Protocol

log = logging.getLogger(__name__)

PREFIX = "TrellisRE"
ADVISORY, ENFORCED = "advisory", "enforced"
MODES = (ADVISORY, ENFORCED)
DEFAULT_MODE = ADVISORY
DEPRECATED = "DEPRECATED"
ACTIVE = "ACTIVE"

#: ImplementedBy: the rule is the design (end 1) and the layout its implementation (end 2), as notebook 05 links it
#: (`link_design_to_implementation(rule, layout)`) and pyegeria's `get_directory_layout` reads it (layout at end 2).
RULE_END_IMPLEMENTED_BY = 1
#: GovernedBy: the folder at end 1, the rule at end 2 (Egeria's LayoutStandardReader).
FOLDER_END_GOVERNED_BY = 1
RULE_END_GOVERNED_BY = 2

# What a profile can be, before any Egeria read.
PUBLISHABLE, REFUSED, EMPTY, UNLOADABLE = "publishable", "refused", "empty", "unloadable"
EMPTY_WORDS = "this profile only says which files matter; it has no layout for Egeria to check"

# The card's state per chosen profile.
NOT_PUBLISHED = "not published"
PUBLISHED = "published"
PARTLY = "partly published"
WITHDRAWN = "withdrawn"
NOT_PUBLISHABLE = "not publishable"
TWO_RULES = "two layout-standard rules"
UNREADABLE = "could not read"

#: RE's own record of a press (resource scope events): who published or withdrew which profile, and when.
RECORD_KIND = "fs_layout_publish"
RECORD_PUBLISHED, RECORD_WITHDRAWN = "published", "withdrawn"


#: Said of each folder in `Prepared.not_judged`.
NOT_INSIDE_WORDS = "Egeria checks that the folder belongs here, not what is inside it"

#: Said of a folder whose rule names another form of the same version of the profile's layout.
EARLIER_FORM_WORDS = "from an earlier form of this layout; publish again to replace it"


class LayoutGatewayError(Exception):
    """An Egeria call failed or answered in a way that cannot be read. Never the same as "not there"."""


class NotVisible(LayoutGatewayError):
    """The qualified name is held by something this person cannot read (or by more than one element)."""


# ── qualified names ──────────────────────────────────────────────────────────────────────────────────────────────

def zone_hash(zones) -> str:
    """The first 8 hex characters of the sha256 of the sorted, de-duplicated zone names joined by commas (no zones:
    the hash of the empty string). Part of the rule's name, so folders with different zones never share a rule."""
    joined = ",".join(sorted({str(z) for z in (zones or []) if z}))
    return hashlib.sha256(joined.encode("utf-8")).hexdigest()[:8]


def layout_hash(config_sha256: str, template: str) -> str:
    """The first 8 hex characters of the sha256 of the configuration hash and the translated layout. The same profile
    translated differently (a newer pyegeria) is a different layout with its own name: what other folders use stays."""
    return hashlib.sha256(f"{config_sha256}\n{template}".encode()).hexdigest()[:8]


def layout_qualified_name(profile_id: str, version: str, cfg8: str) -> str:
    return f"{PREFIX}::DirectorySchemaType::{profile_id}::{version}::{cfg8}"


def rule_qualified_name(profile_id: str, version: str, cfg8: str, mode: str, zones) -> str:
    return f"{PREFIX}::LayoutStandardRule::{profile_id}::{version}::{cfg8}::{mode}::z{zone_hash(zones)}"


#: In a rule's name where the template model puts the layout's configuration hash: the rule of a folder layout
#: specification (Egeria's 0583 model), whose own name carries the profile id and version.
SPECIFICATION_FORM = "spec"


def specification_rule_qualified_name(profile_id: str, version: str, mode: str, zones) -> str:
    return rule_qualified_name(profile_id, version, SPECIFICATION_FORM, mode, zones)


def parse_rule_qualified_name(qn: str) -> dict | None:
    """{profile_id, version, cfg8, mode, zone_hash} of one of RE's layout rules; None for any other name."""
    parts = str(qn or "").split("::")
    if len(parts) != 7 or parts[:2] != [PREFIX, "LayoutStandardRule"] or not parts[6].startswith("z"):
        return None
    return {"profile_id": parts[2], "version": parts[3], "cfg8": parts[4], "mode": parts[5], "zone_hash": parts[6][1:]}


def segment_qualified_name(layout_qn: str, path: str) -> str:
    from pyegeria.core.directory_layout import segment_qualified_name as sqn

    return sqn(layout_qn, path)


# ── the profile, translated ──────────────────────────────────────────────────────────────────────────────────────

@dataclass
class Prepared:
    """A chosen profile made ready to publish: the translation and the names, or why it cannot be published."""

    profile_id: str
    state: str                                   # PUBLISHABLE | REFUSED | EMPTY | UNLOADABLE
    reason: str = ""
    version: str = ""
    cfg8: str = ""
    source: str = ""                             # shipped | trellis | user
    template: str = ""
    not_carried: list = field(default_factory=list)       # {"gap", "item", "what"}
    not_judged: list = field(default_factory=list)        # path patterns of the folders Egeria does not look inside
    additional_properties: dict = field(default_factory=dict)
    description: str = ""
    segments: list = field(default_factory=list)          # template_to_segments(template)
    profile_zones: list = field(default_factory=list)
    #: Egeria's 0583 model: the profile as a folder layout specification (pyegeria `profile_to_specification`), and
    #: each profile it extends as its own specification, bases first. None when the profile does not translate.
    specification: object = None
    bases: list = field(default_factory=list)             # [(profile_id, Translation)], deepest first
    specification_refusal: str = ""
    #: Rule id -> what the profile (or one it extends) says the rule is about, for the lines that name a rule.
    rule_words: dict = field(default_factory=dict)

    def gap_line(self, n: dict) -> str:
        """One thing Egeria will not check: the rule, why, and what the rule asks, in the profile's own words."""
        item = str(n.get("item") or "")
        about = self.rule_words.get(item) or self.rule_words.get(item.split(" ")[0]) or ""
        return f"{item}: {n.get('what')}" + (f" · {about}" if about else "")

    @property
    def specification_qn(self) -> str:
        from pyegeria.layout.specification import specification_qualified_name

        return specification_qualified_name(self.profile_id, self.version)

    @property
    def layout_qn(self) -> str:
        return layout_qualified_name(self.profile_id, self.version, self.cfg8)

    def rule_qn(self, mode: str, folder_zones) -> str:
        return rule_qualified_name(self.profile_id, self.version, self.cfg8, mode, folder_zones)

    @property
    def specification_publishable(self) -> bool:
        return bool(self.specification is not None and self.specification.publishable)

    @property
    def can_publish(self) -> bool:
        """Publishable by at least one model: the old template, or a folder layout specification (0583). Which one
        is used is the Egeria's: `publish` asks it, and refuses in the profile's own words where it cannot be said."""
        return self.state == PUBLISHABLE or self.specification_publishable

    def specification_not_carried(self) -> list[dict]:
        """What the specification, and those of the profiles it extends, cannot say ({"gap", "item", "what"})."""
        return [n for t in [self.specification, *(base for _, base in self.bases)] if t is not None
                for n in t.not_carried]

    def required_folders(self) -> dict[str, list[str]]:
        """Folder key -> the name patterns of the folders the specification (or one it extends) requires in it: Egeria
        looks inside those even where it does not judge the rest of the folder."""
        out: dict[str, list[str]] = {}
        for t in [self.specification, *(base for _, base in self.bases)]:
            folders = {s["key"]: s["namePattern"] for s in t.segments if s["segmentType"] == "directory"} if t else {}
            for rule in t.rules if t else ():
                if rule["kind"] == "required" and rule["segment"] in folders:
                    out.setdefault(rule["folder"], []).append(folders[rule["segment"]])
        return out

    def not_carried_words(self) -> list[str]:
        """What Egeria will not check, one plain sentence each. A folder it does not look inside is named by its path,
        not by its path pattern's id."""
        rest = [n for n in self.not_carried if not (self.not_judged and str(n.get("item")).endswith(" contents"))]
        return ([f"{path}: {NOT_INSIDE_WORDS}" for path in self.not_judged]
                + [self.gap_line(n) for n in rest])

    def segment_count(self) -> int:
        return _count(self.segments)


def _count(segments) -> int:
    return sum(1 + _count(s.get("children") or []) for s in segments or [])


def profile_zones_setting() -> list[str]:
    """The zones of the install's own profiles' layouts (`LAYOUT_PROFILES_ZONES`); [] means no zones."""
    from resource_explorer.config import get_config

    return get_config().layout.profiles_zone_list()


def _entries():
    from trellis_layout.recognizer.layout_profile import available_profiles

    from resource_explorer import layout_profile_choice as lpc

    return available_profiles(lpc.profile_dirs())


def _source_of(entry) -> str:
    from pathlib import Path

    from resource_explorer import layout_profile_choice as lpc

    if entry.source != "user":
        return entry.source
    return "trellis" if Path(entry.path).resolve().parent == lpc.trellis_profiles_dir().resolve() else "user"


def _rule_words(profiles: list[dict]) -> dict[str, str]:
    """Rule id -> the first sentence of its `evidence` without its asides in brackets, from every section of the
    profiles that lists rules."""
    out: dict[str, str] = {}
    for raw in profiles:
        for section in raw.values() if isinstance(raw, dict) else ():
            for rule in section if isinstance(section, list) else ():
                if isinstance(rule, dict) and rule.get("id") and isinstance(rule.get("evidence"), str):
                    out.setdefault(str(rule["id"]), re.split(
                        r";|\.\s", re.sub(r"\s*\([^()]*\)", "", " ".join(rule["evidence"].split())))[0].strip(" ."))
    return out


def prepare(profile_id: str, *, entries=None, profile_zones: list[str] | None = None) -> Prepared:
    """`profile_id` translated with its whole `extends` chain (pyegeria `profile_to_template(extended=...)`), with its
    configuration hash and the zones its layout gets. Never raises: a profile that cannot be published says why."""
    import yaml
    from pyegeria.core.directory_layout import template_to_segments
    from pyegeria.layout.configuration import config_sha256
    from pyegeria.layout.translate import LayoutTemplateError, profile_to_template

    entries = list(entries if entries is not None else _entries())
    by_id: dict = {}
    for e in entries:
        if e.ok and e.profile is not None and e.profile_id not in by_id:
            by_id[e.profile_id] = e        # the listing puts shipped profiles first: a shipped id is never shadowed
    entry = by_id.get(profile_id)
    if entry is None:
        return Prepared(profile_id, UNLOADABLE, reason=f"the profile {profile_id} is not available or does not load")
    try:
        raw = _read_yaml(entry.path, yaml)
        extended: dict = {}
        todo = list(entry.profile.extends or ())
        while todo:
            pid = todo.pop(0)
            if pid in extended:
                continue
            base = by_id.get(pid)
            if base is None:
                return Prepared(profile_id, UNLOADABLE, reason=f"it extends {pid}, which is not available")
            extended[pid] = _read_yaml(base.path, yaml)
            todo += list(base.profile.extends or ())
        configuration = config_sha256(entry.profile)
    except (OSError, ValueError) as exc:
        return Prepared(profile_id, UNLOADABLE, reason=f"the profile could not be read ({exc})")
    source = _source_of(entry)
    zones = [] if source in ("shipped", "trellis") else list(
        profile_zones if profile_zones is not None else profile_zones_setting())
    base = Prepared(profile_id, PUBLISHABLE, version=str(entry.profile.version), cfg8=configuration[:8], source=source,
                    profile_zones=zones, rule_words=_rule_words([raw, *extended.values()]))
    _prepare_specification(base, raw, extended)
    try:
        t = profile_to_template(raw, extended)
    except LayoutTemplateError as exc:
        base.state, base.reason = REFUSED, _plain_refusal(str(exc), profile_id)
        return base
    base.not_carried = list(t.not_carried)
    base.not_judged = list(t.not_judged)
    if not t.publishable:
        base.state, base.reason = EMPTY, EMPTY_WORDS
        return base
    base.template, base.cfg8 = t.template, layout_hash(configuration, t.template)
    base.additional_properties = t.additional_properties()
    base.description = t.description()
    base.segments = template_to_segments(t.template)
    return base


def _prepare_specification(prep: Prepared, raw: dict, extended: dict) -> None:
    """The same profile for Egeria's 0583 model: its specification and those of the profiles it extends (bases
    first). A profile that translates for the template model but not here is publishable only the old way; the
    reason is kept for an Egeria that has 0583."""
    from pyegeria.layout.specification import LayoutTemplateError, profile_to_specification

    try:
        prep.specification = profile_to_specification(raw, extended)
        order: list = []

        def visit(pid: str) -> None:
            # Only the bases with checks of their own are their own specifications (Translation.extends); each
            # one's own bases are published before it.
            if any(pid == done for done, _ in order):
                return
            base = profile_to_specification(extended[pid], extended)
            for deeper in base.extends:
                visit(deeper)
            order.append((pid, base))

        for pid in prep.specification.extends:
            visit(pid)
        prep.bases = order
    except LayoutTemplateError as exc:
        prep.specification, prep.bases = None, []
        prep.specification_refusal = _plain_refusal(str(exc), prep.profile_id)


def _read_yaml(path, yaml) -> dict:
    with open(path, encoding="utf-8") as fh:
        doc = yaml.safe_load(fh)
    if not isinstance(doc, dict):
        raise ValueError(f"{path} is not a profile")  # noqa: TRY004 - caught with OSError as "could not be read"
    return doc


def _plain_refusal(text: str, profile_id: str) -> str:
    """pyegeria's refusal in one plain sentence. Its message wraps the reason in backticks after "->"
    ("... -> `profile_to_template: required RQ-session has a form that is not translated`. * Context ..."); the
    method prefix, the error id and the boilerplate around it are left out."""
    import re

    m = re.search(r"->\s*`([^`]+)`", text)
    why = m.group(1) if m else " ".join(text.split())
    why = re.sub(r"^profile_to_template:\s*", "", why)
    why = re.sub(rf"^{re.escape(profile_id)}:\s*", "", why).strip().rstrip(".")
    return f"Egeria's layout grammar cannot say this profile's layout: {why}"


# ── the Egeria side ──────────────────────────────────────────────────────────────────────────────────────────────

@dataclass
class RuleRead:
    guid: str
    qualified_name: str
    mode: str = ""
    content_status: str = ""
    created_by: str = ""
    create_time: str = ""
    updated_by: str = ""
    update_time: str = ""


class LayoutGateway(Protocol):
    def has_specification(self) -> bool | None: ...
    def publish_specification(self, translation, *, rule_guid: str, bases: dict, zones: list[str]): ...
    def find(self, qualified_name: str, type_name: str) -> str: ...
    def create_layout(self, qualified_name: str, *, display_name: str, description: str, version: str,
                      additional_properties: dict, zones: list[str]) -> str: ...
    def create_segment(self, parent_guid: str, position: int, segment: dict, *, parent_is_schema_type: bool,
                       qualified_name: str, anchor_guid: str) -> str: ...
    def read_layout(self, layout_guid: str) -> dict: ...
    def create_rule(self, qualified_name: str, *, display_name: str, mode: str, description: str, version: str,
                    additional_properties: dict, zones: list[str]) -> str: ...
    def read_rule(self, rule_guid: str) -> RuleRead | None: ...
    def rule_implements(self, rule_guid: str, layout_guid: str) -> bool: ...
    def link_implemented_by(self, rule_guid: str, layout_guid: str) -> None: ...
    def folder_rules(self, folder_guid: str) -> list[RuleRead]: ...
    def governed_folders(self, rule_guid: str) -> list[str]: ...
    def link_governed_by(self, folder_guid: str, rule_guid: str) -> None: ...
    def unlink_governed_by(self, folder_guid: str, rule_guid: str) -> None: ...
    def activate_rule(self, rule_guid: str) -> None: ...
    def zones_of(self, guid: str) -> list[str]: ...


# ── once only: one press of a profile at a time ──────────────────────────────────────────────────────────────────

_locks: dict[str, threading.Lock] = {}
_locks_guard = threading.Lock()


class Busy(Exception):
    """Another press of the same profile is running in this Resource Explorer."""


def _lock_for(key: str) -> threading.Lock:
    with _locks_guard:
        return _locks.setdefault(key, threading.Lock())


# ── publish ──────────────────────────────────────────────────────────────────────────────────────────────────────

@dataclass
class Outcome:
    profile_id: str
    state: str                                   # PUBLISHED | PARTLY
    words: str
    mode: str = ""
    layout_qn: str = ""
    rule_qn: str = ""
    parts: dict = field(default_factory=dict)
    not_carried: list = field(default_factory=list)

    def as_dict(self) -> dict:
        return {"profile_id": self.profile_id, "state": self.state, "words": self.words, "mode": self.mode,
                "layout_qn": self.layout_qn, "rule_qn": self.rule_qn, "parts": self.parts,
                "not_carried": self.not_carried}


class _Stop(Exception):
    def __init__(self, words: str):
        super().__init__(words)
        self.words = words


def publish(prep: Prepared, *, mode: str, folder_guid: str, folder_zones: list[str],
            gateway: LayoutGateway, progress=None) -> Outcome:
    """Publish `prep` and bind `folder_guid` to it, once only. Each part is found before it is created and read back
    after; the first part that fails stops the press, and the outcome says which parts exist (never "published").
    Raises Busy when another press of this profile is running, ValueError for a profile that cannot be published."""
    if prep.state != PUBLISHABLE and not prep.specification_publishable:
        raise ValueError(f"{prep.profile_id} is not publishable: {prep.reason}")
    if mode not in MODES:
        raise ValueError(f"mode must be one of {', '.join(MODES)}, not {mode!r}")
    lock = _lock_for(prep.layout_qn)
    if not lock.acquire(blocking=False):
        raise Busy(f"a publish of {prep.profile_id} is already running")
    try:
        model = gateway.has_specification()
    except LayoutGatewayError:
        model = None
    try:
        if model is None:
            return Outcome(prep.profile_id, PARTLY, f"Not published: {UNKNOWN_MODEL_WORDS}. In Egeria now: nothing.",
                           mode=mode, not_carried=will_not_check(prep, None))
        if model:
            return _publish_specification(prep, mode, folder_guid, list(folder_zones or []), gateway,
                                          progress or (lambda words: None))
        if prep.state != PUBLISHABLE:
            return Outcome(prep.profile_id, PARTLY, f"Not published: {prep.reason}. In Egeria now: nothing.",
                           mode=mode, not_carried=prep.not_carried_words())
        return _publish(prep, mode, folder_guid, list(folder_zones or []), gateway, progress or (lambda words: None))
    finally:
        lock.release()


def _publish(prep: Prepared, mode: str, folder_guid: str, folder_zones: list[str], gateway, progress) -> Outcome:
    from pyegeria.core.directory_layout import segments_to_template

    rule_qn = prep.rule_qn(mode, folder_zones)
    parts: dict = {}
    out = Outcome(prep.profile_id, PARTLY, "", mode=mode, layout_qn=prep.layout_qn, rule_qn=rule_qn, parts=parts,
                  not_carried=prep.not_carried_words())
    try:
        progress("the layout")
        layout_guid = _once(parts, "layout", gateway, prep.layout_qn, "DirectorySchemaType", lambda: gateway.create_layout(
            prep.layout_qn, display_name=f"{prep.profile_id} {prep.version} layout", description=prep.description,
            version=prep.version, additional_properties=prep.additional_properties, zones=prep.profile_zones),
            zones=prep.profile_zones)
        if parts["layout"]["state"] == "found":
            progress("comparing the layout already in Egeria")
            _unchanged(parts, prep, _guard(parts, "check", "the layout already in Egeria could not be read",
                                           lambda: gateway.read_layout(layout_guid)))
        _segments(parts, prep, layout_guid, gateway, progress)
        progress("reading the layout back")
        stored = _guard(parts, "check", "the layout could not be read back", lambda: gateway.read_layout(layout_guid))
        unlinked = _not_linked(prep, stored)
        if unlinked:
            parts["segments"]["not_linked"] = unlinked
            raise _Stop(f"{len(unlinked)} segment(s) are in Egeria but not linked under their parent "
                        f"({', '.join(unlinked[:5])}); pyegeria has no call to link an existing segment, so Egeria's "
                        "survey would not check them")
        if _lines(segments_to_template(stored.get("segments") or [])) != _lines(prep.template):
            parts["check"] = {"ok": False}
            raise _Stop(DIFFERS_WORDS)
        parts["check"] = {"ok": True}
        progress("the layout-standard rule and the folder's binding")
        rule_guid = _once(parts, "rule", gateway, rule_qn, "LayoutStandardRule", lambda: gateway.create_rule(
            rule_qn, display_name=f"{prep.profile_id} {prep.version} layout ({mode})", mode=mode,
            description=prep.description, version=prep.version, additional_properties=prep.additional_properties,
            zones=folder_zones), zones=folder_zones)
        if parts["rule"]["state"] == "found":
            _active(parts, gateway, rule_guid)
        _implemented_by(parts, gateway, rule_guid, layout_guid)
        _bind(parts, prep, gateway, folder_guid, rule_guid)
    except _Stop as stop:
        out.words = f"Not published: {stop.words}. In Egeria now: {_existing(parts)}."
        return out
    out.state = PUBLISHED
    out.words = (f"Published {prep.profile_id} {prep.version} ({mode}): " + _existing(parts)
                 + (f". Egeria will not check: {'; '.join(out.not_carried)}" if out.not_carried else "") + ".")
    return out


#: Said when RE cannot tell which layout model the Egeria has: it never publishes the old way to an Egeria that may
#: have the new one, where the survey would ignore it.
UNKNOWN_MODEL_WORDS = ("Egeria could not be asked whether it has folder layout specifications, so RE cannot tell "
                       "which way to publish; nothing was sent. Try again when Egeria answers")


def will_not_check(prep: Prepared, model: bool | None) -> list[str]:
    """What Egeria will not check, in the form this Egeria would be sent: the specification's own list, unless Egeria
    has answered that it has no folder layout specifications (`model` False) or the profile cannot be one."""
    if model is False or not prep.specification_publishable:
        return prep.not_carried_words()
    return _specification_gap_words(prep)


def _publish_specification(prep: Prepared, mode: str, folder_guid: str, folder_zones: list[str], gateway,
                           progress) -> Outcome:
    """Egeria's 0583 model: the layout-standard rule, the profiles it extends and the profile itself as folder layout
    specifications (pyegeria `publish_specification`, which finds before it creates and binds the specification to the
    rule with DataFolderLayoutDefinition), then the folder's GovernedBy. Never the old DirectorySchemaType."""
    spec = prep.specification
    rule_qn = specification_rule_qualified_name(prep.profile_id, prep.version, mode, folder_zones)
    parts: dict = {}
    out = Outcome(prep.profile_id, PARTLY, "", mode=mode, layout_qn=prep.specification_qn, rule_qn=rule_qn,
                  parts=parts, not_carried=_specification_gap_words(prep))
    try:
        if spec is None:
            raise _Stop(prep.specification_refusal or "this profile cannot be made into a folder layout specification")
        if not spec.publishable:
            raise _Stop(EMPTY_WORDS)
        progress("the layout-standard rule")
        rule_guid = _once(parts, "rule", gateway, rule_qn, "LayoutStandardRule", lambda: gateway.create_rule(
            rule_qn, display_name=f"{prep.profile_id} {prep.version} layout ({mode})", mode=mode,
            description=spec.description(), version=prep.version, additional_properties=spec.additional_properties(),
            zones=folder_zones), zones=folder_zones)
        if parts["rule"]["state"] == "found":
            _active(parts, gateway, rule_guid)
        bases: dict = {}
        for base_id, base in prep.bases:
            progress(f"the layout it extends, {base_id}")
            done = _guard(parts, "bases", f"the layout {base_id} that this profile extends could not be published",
                          lambda base=base: gateway.publish_specification(base, rule_guid="", bases=dict(bases),
                                                                          zones=prep.profile_zones))
            bases[base_id] = done.specification_guid
            parts.setdefault("bases", {"state": "done", "published": []})["published"].append(
                {"profile_id": base_id, "qualified_name": done.qualified_name, **_counts(done)})
        progress("the layout specification")
        done = _guard(parts, "specification", "the layout specification could not be published",
                      lambda: gateway.publish_specification(spec, rule_guid=rule_guid, bases=bases,
                                                            zones=prep.profile_zones))
        parts["specification"] = {"state": _spec_state(done), "guid": done.specification_guid,
                                  "qualified_name": done.qualified_name, **_counts(done),
                                  "stale": list(done.stale or [])}
        progress("the folder's binding")
        _bind(parts, prep, gateway, folder_guid, rule_guid)
    except _Stop as stop:
        out.words = f"Not published: {stop.words}. In Egeria now: {_existing(parts)}."
        return out
    out.state = PUBLISHED
    stale = parts["specification"]["stale"]
    out.words = (f"Published {prep.profile_id} {prep.version} ({mode}) as a folder layout specification: "
                 + _existing(parts)
                 + (f". No longer in the profile, kept in Egeria: {len(stale)} path segment(s)" if stale else "")
                 + (f". Egeria will not check: {'; '.join(out.not_carried)}" if out.not_carried else "") + ".")
    return out


def _counts(done) -> dict:
    return {k: int(getattr(done, k, 0) or 0) for k in ("created", "updated", "unchanged", "linked", "relinked",
                                                        "detached", "not_rezoned")}


def _spec_state(done) -> str:
    """"created", "updated" or "unchanged": a re-run that changes nothing says unchanged."""
    if getattr(done, "created", 0):
        return "created"
    if getattr(done, "updated", 0) or getattr(done, "linked", 0) or getattr(done, "relinked", 0) \
            or getattr(done, "detached", 0):
        return "updated"
    return "unchanged"


def _specification_gap_words(prep: Prepared) -> list[str]:
    """What Egeria will not check under the specification model, one plain sentence each, once: the profile's own and
    those of the layouts it extends, which are published with it."""
    if prep.specification is None:
        return prep.not_carried_words()
    specs = [prep.specification, *(base for _, base in prep.bases)]
    folders = [f"{path}: {NOT_INSIDE_WORDS}" for t in specs for path in t.not_judged]
    rest = [prep.gap_line(n) for t in specs for n in t.not_carried
            if not (t.not_judged and str(n.get("item")).endswith(" contents"))]
    return list(dict.fromkeys(folders + rest))


def _guard(parts: dict, part: str, what: str, call):
    try:
        return call()
    except LayoutGatewayError as exc:
        parts.setdefault(part, {}).update(state="failed", error=str(exc)[:400])
        raise _Stop(f"{what} ({exc})") from exc


def _once(parts: dict, part: str, gateway, qn: str, type_name: str, create, *, zones: list[str]) -> str:
    """Find `qn`, else create it; never a second one. "Not visible" is a refusal, never a create. What is created has
    its zones read back: Egeria's access connector adds the creator's account `defaultZones` to the zones asked for
    (OpenMetadataAccessSecurityConnector.getZonesForUser), so an element in other zones than these stops the press."""
    try:
        guid = gateway.find(qn, type_name)
    except NotVisible as exc:
        parts[part] = {"state": "not visible", "qualified_name": qn, "error": str(exc)[:400]}
        raise _Stop(f"{_PART_WORDS[part]} {qn} is held in Egeria by something you cannot see ({exc}); nothing was created, "
                    "so no duplicate was made. Ask someone who can see it to publish") from exc
    except LayoutGatewayError as exc:
        parts[part] = {"state": "failed", "qualified_name": qn, "error": str(exc)[:400]}
        raise _Stop(f"{_PART_WORDS[part]} could not be looked up ({exc})") from exc
    if guid:
        parts[part] = {"state": "found", "guid": guid, "qualified_name": qn}
        return guid
    guid = _guard(parts, part, f"{_PART_WORDS[part]} could not be created", create)
    parts[part] = {"state": "created", "guid": guid, "qualified_name": qn}
    got = _guard(parts, part, f"the zones of {_PART_WORDS[part]} could not be read back", lambda: gateway.zones_of(guid))
    if set(got) != {z for z in zones if z}:
        parts[part].update(zones=sorted(got))
        raise _Stop(f"{_PART_WORDS[part]} was created in zone(s) {_zone_words(got)}, not {_zone_words(zones)} as asked "
                    "(Egeria adds the creator's default zones); people outside those zones cannot see it and would make "
                    "a second copy. Ask an Egeria administrator to correct its zones before publishing again")
    return guid


def _zone_words(zones) -> str:
    zones = sorted({z for z in zones or [] if z})
    return ", ".join(zones) if zones else "none"


def _active(parts: dict, gateway, rule_guid: str) -> None:
    """A found rule that a withdraw marked DEPRECATED is made ACTIVE again before it is bound, and read back; a
    publish never binds a folder to a deprecated rule."""
    rule = _guard(parts, "rule", "the layout-standard rule could not be read", lambda: gateway.read_rule(rule_guid))
    if rule is None:
        parts["rule"].update(state="failed", error="not readable")
        raise _Stop("the layout-standard rule was found but could not be read")
    if rule.content_status != DEPRECATED:
        return
    _guard(parts, "rule", "the deprecated layout-standard rule could not be made active again",
           lambda: gateway.activate_rule(rule_guid))
    back = _guard(parts, "rule", "the layout-standard rule could not be read back", lambda: gateway.read_rule(rule_guid))
    if back is None or back.content_status != ACTIVE:
        parts["rule"].update(state="failed", error=f"reads back as {getattr(back, 'content_status', 'nothing')}")
        raise _Stop("the deprecated layout-standard rule did not read back as ACTIVE")
    parts["rule"]["state"] = "found deprecated, made active again"


def _walk(segments, parent_path: str = ""):
    """(segment, path, position, parent path) for every segment, depth first, positions counted from 1."""
    for i, seg in enumerate(segments or [], start=1):
        path = f"{parent_path}/{seg['namePattern']}" if parent_path else seg["namePattern"]
        yield seg, path, i, parent_path
        yield from _walk(seg.get("children") or [], path)


#: How often the segment walk says where it is (a large profile is hundreds of Egeria calls).
PROGRESS_EVERY = 25


def _segments(parts: dict, prep: Prepared, layout_guid: str, gateway, progress=lambda words: None) -> None:
    tally = {"total": prep.segment_count(), "created": 0, "found": 0}
    parts["segments"] = tally
    guids = {"": layout_guid}
    for seg, path, position, parent_path in _walk(prep.segments):
        qn = segment_qualified_name(prep.layout_qn, path)
        try:
            guid = gateway.find(qn, "PathSegmentAttribute")
        except LayoutGatewayError as exc:
            tally.update(state="failed", error=f"{path}: {exc}"[:400])
            raise _Stop(f"the segment {path} could not be looked up ({exc})") from exc
        if guid:
            tally["found"] += 1
        else:
            try:
                guid = gateway.create_segment(guids[parent_path], position, seg, parent_is_schema_type=not parent_path,
                                              qualified_name=qn, anchor_guid=layout_guid)
            except LayoutGatewayError as exc:
                tally.update(state="failed", error=f"{path}: {exc}"[:400])
                raise _Stop(f"the segment {path} could not be created ({exc})") from exc
            tally["created"] += 1
        guids[path] = guid
        done = tally["created"] + tally["found"]
        if done % PROGRESS_EVERY == 0 or done == tally["total"]:
            progress(f"segments {done} of {tally['total']}")
    tally["state"] = "found" if not tally["created"] else "created"


DIFFERS_WORDS = "the layout stored in Egeria under this name is not the one this profile gives"


def _unchanged(parts: dict, prep: Prepared, stored: dict) -> None:
    """Stops the press, before anything is written to the layout, when the layout already in Egeria has an entry this
    profile's does not, the same entry with other settings, or the entries in another order (Egeria takes the first
    that fits). Entries that are only missing are an earlier press that did not finish: this one adds them."""
    from pyegeria.core.directory_layout import segments_to_template

    def settings(seg: dict) -> list[str]:
        return _lines(segments_to_template([{k: v for k, v in seg.items() if k != "children"}]))

    def differences(theirs: list, ours: list, parent: str) -> list[str]:
        mine = {s["namePattern"]: s for s in ours or []}
        names = [str(s.get("namePattern") or "") for s in theirs or []]
        found = [f"{parent}{n} is not in this profile's layout" for n in names if n not in mine]
        if not found and names != [n for n in mine if n in names]:
            found.append(f"the entries of {parent or 'the top folder'} are repeated or in another order")
        for seg, name in zip(theirs or [], names):
            if name in mine:
                if settings(seg) != settings(mine[name]):
                    found.append(f"{parent}{name} has other settings")
                found += differences(seg.get("children"), mine[name].get("children"), f"{parent}{name}/")
        return found

    found = differences(stored.get("segments"), prep.segments, "")
    if found:
        parts["check"] = {"ok": False, "differences": found[:20]}
        raise _Stop(f"{DIFFERS_WORDS} ({'; '.join(found[:3])}{'; and more' if len(found) > 3 else ''}), so nothing was "
                    "written to it")


def _not_linked(prep: Prepared, stored: dict) -> list[str]:
    """The segments of the profile that are not under their parent in the layout as Egeria returns it (by
    qualified name: a segment found by name but not linked, or linked elsewhere, is listed)."""
    at: dict[str, str] = {}

    def walk(segs, parent_qn):
        for s in segs or []:
            if s.get("qualifiedName"):
                at[s["qualifiedName"]] = parent_qn
            walk(s.get("children"), s.get("qualifiedName") or "")
    walk(stored.get("segments") or [], "")
    missing = []
    for _seg, path, _pos, parent_path in _walk(prep.segments):
        qn = segment_qualified_name(prep.layout_qn, path)
        parent_qn = segment_qualified_name(prep.layout_qn, parent_path) if parent_path else ""
        if at.get(qn, None) != parent_qn:
            missing.append(path)
    return missing


def _lines(template: str) -> list[str]:
    return [ln.strip() for ln in (template or "").splitlines() if ln.strip() and not ln.strip().startswith("#")]


def _implemented_by(parts: dict, gateway, rule_guid: str, layout_guid: str) -> None:
    """ImplementedBy, checked from the RULE's side (get_directory_layout names only one rule)."""
    if _guard(parts, "implemented_by", "the layout-standard rule's ImplementedBy could not be read",
              lambda: gateway.rule_implements(rule_guid, layout_guid)):
        parts["implemented_by"] = {"state": "found"}
        return
    _guard(parts, "implemented_by", "the layout-standard rule could not be linked to the layout",
           lambda: gateway.link_implemented_by(rule_guid, layout_guid))
    if not _guard(parts, "implemented_by", "the layout-standard rule's ImplementedBy could not be read back",
                  lambda: gateway.rule_implements(rule_guid, layout_guid)):
        parts["implemented_by"] = {"state": "failed", "error": "linked, but the link did not read back"}
        raise _Stop("the layout-standard rule's link to the layout did not read back")
    parts["implemented_by"] = {"state": "created"}


def _bind(parts: dict, prep: Prepared, gateway, folder_guid: str, rule_guid: str) -> None:
    """GovernedBy from the folder to the rule, then (a mode or zone change) the folder's other rules of this profile
    detached: linked first, so a press that stops part way leaves two rules (said on the card), never none."""
    before = _guard(parts, "governed_by", "the folder's layout-standard rules could not be read",
                    lambda: gateway.folder_rules(folder_guid))
    if any(r.guid == rule_guid for r in before):
        parts["governed_by"] = {"state": "found"}
    else:
        _guard(parts, "governed_by", "the folder could not be bound to the layout-standard rule",
               lambda: gateway.link_governed_by(folder_guid, rule_guid))
        parts["governed_by"] = {"state": "created"}
    others = [r for r in before if r.guid != rule_guid and _same_profile(r, prep.profile_id)]
    detached = []
    for r in others:
        _guard(parts, "governed_by", f"the folder's earlier layout-standard rule {r.qualified_name} could not be detached",
               lambda r=r: gateway.unlink_governed_by(folder_guid, r.guid))
        detached.append(r.qualified_name)
    after = _guard(parts, "governed_by", "the folder's layout-standard rules could not be read back",
                   lambda: gateway.folder_rules(folder_guid))
    mine = [r for r in after if _same_profile(r, prep.profile_id)]
    if [r.guid for r in mine] != [rule_guid]:
        parts["governed_by"] = {"state": "failed", "error": f"{len(mine)} layout-standard rule(s) of this profile on the folder"}
        raise _Stop(f"the folder reads back with {len(mine)} layout-standard rule(s) of this profile, not the one just bound")
    if detached:
        parts["governed_by"]["detached"] = detached


def _same_profile(rule: RuleRead, profile_id: str) -> bool:
    p = parse_rule_qualified_name(rule.qualified_name)
    return bool(p and p["profile_id"] == profile_id)


_PART_WORDS = {"layout": "the layout", "segments": "its segments", "rule": "the layout-standard rule",
               "bases": "the layouts it extends", "specification": "the layout specification",
               "implemented_by": "the layout-standard rule's link to the layout", "governed_by": "the folder's binding"}


def _existing(parts: dict) -> str:
    """Which parts are in Egeria now, in words: "the layout (found), its segments (12 created) ..."."""
    said = []
    for key, words in _PART_WORDS.items():
        p = parts.get(key)
        if not p:
            continue
        state = p.get("state", "")
        if key == "bases":
            state = ", ".join(f"{b['profile_id']} {_spec_state_of(b)}" for b in p.get("published") or []) or state
        if key == "specification" and state != "failed":
            state = (f"{state}: {p.get('created', 0)} created, {p.get('updated', 0)} updated, "
                     f"{p.get('unchanged', 0)} unchanged")
        if key == "segments":
            state = (f"{p.get('created', 0)} created, {p.get('found', 0)} found of {p.get('total', 0)}"
                     + (" (stopped)" if p.get("state") == "failed" else ""))
        said.append(f"{words} ({state})")
    return ", ".join(said) if said else "nothing"


def _spec_state_of(counts: dict) -> str:
    return "created" if counts.get("created") else "updated" if any(
        counts.get(k) for k in ("updated", "linked", "relinked", "detached")) else "unchanged"


# ── withdraw ─────────────────────────────────────────────────────────────────────────────────────────────────────

def withdraw(profile_id: str, *, folder_guid: str, gateway: LayoutGateway) -> dict:
    """Detach this folder's GovernedBy from every layout-standard rule of `profile_id`, and read the folder back.
    Nothing else: no rule is marked DEPRECATED and nothing is deleted.

    **Decision (project owner, 2026-12-10):** withdraw is detach only. A rule may govern folders the person
    withdrawing cannot read (Egeria hides them), so "no folder is left on it" cannot be known, and deprecating it
    could change what Egeria checks for someone else. A rule no folder uses stays ACTIVE and governs nothing.
    {"state", "words", "detached"}."""
    rules = [r for r in gateway.folder_rules(folder_guid) if _same_profile(r, profile_id)]
    if not rules:
        return {"state": NOT_PUBLISHED, "words": f"{profile_id} is not bound to this folder in Egeria; nothing to withdraw",
                "detached": []}
    detached = []
    for r in rules:
        gateway.unlink_governed_by(folder_guid, r.guid)
        detached.append(r.qualified_name)
    left = [r for r in gateway.folder_rules(folder_guid) if _same_profile(r, profile_id)]
    if left:
        raise LayoutGatewayError(f"{len(left)} layout-standard rule(s) of {profile_id} are still on the folder after the detach")
    return {"state": WITHDRAWN, "detached": detached,
            "words": (f"Withdrawn: {profile_id} no longer governs this folder. The layout and its layout-standard rule "
                      "stay in Egeria for any other folder bound to them; nothing was deleted or deprecated.")}


# ── the card's state per chosen profile ──────────────────────────────────────────────────────────────────────────

def profile_state(prep: Prepared, *, folder_guid: str, gateway: LayoutGateway | None, record: dict | None) -> dict:
    """What the card shows for one chosen profile. `record`: RE's latest press of it ({choice, author, changed_at})
    or None. Reads Egeria only to say what is there; writes nothing."""
    model = None                   # whether this Egeria has folder layout specifications; None: not known
    if gateway is not None and folder_guid and prep.can_publish:
        try:
            model = gateway.has_specification()
        except LayoutGatewayError:
            model = None
    base = {"profile_id": prep.profile_id, "version": prep.version, "not_carried": will_not_check(prep, model),
            "segments": prep.segment_count(), "profile_zones": prep.profile_zones, "source": prep.source}
    if not prep.can_publish:
        return {**base, "state": NOT_PUBLISHABLE, "kind": prep.state, "words": prep.reason}
    if gateway is None or not folder_guid:
        return {**base, "state": NOT_PUBLISHED, "words": "not published to Egeria"}
    if prep.state != PUBLISHABLE:
        # Only a folder layout specification can say this profile: on an Egeria without 0583 it stays not publishable,
        # in the profile's own words. An Egeria that cannot say which model it has is left to the press, which says so.
        if model is False:
            return {**base, "state": NOT_PUBLISHABLE, "kind": prep.state, "words": prep.reason}
    try:
        rules = [r for r in gateway.folder_rules(folder_guid) if _same_profile(r, prep.profile_id)]
    except LayoutGatewayError as exc:
        return {**base, "state": UNREADABLE, "words": f"Egeria could not be read ({exc})"}
    if len(rules) > 1:
        return {**base, "state": TWO_RULES, "rules": [r.qualified_name for r in rules],
                "words": "two layout-standard rules: the mode change did not finish. Publish again to finish it"}
    if rules:
        r = rules[0]
        p = parse_rule_qualified_name(r.qualified_name) or {}
        current = (p.get("version") == prep.version if p.get("cfg8") == SPECIFICATION_FORM
                   else (p.get("version"), p.get("cfg8")) == (prep.version, prep.cfg8))
        older = ("" if current else EARLIER_FORM_WORDS if p.get("version") == prep.version
                 else f"from version {p.get('version')} of the profile, which has changed; publish again to replace it")
        if r.content_status == DEPRECATED:
            return {**base, "state": PARTLY, "rule": r.qualified_name,
                    "words": "bound to a layout-standard rule that is marked DEPRECATED. Publish again to make it active"}
        return {**base, "state": PUBLISHED, "mode": p.get("mode", ""), "rule": r.qualified_name, "current": current,
                "published_by": r.created_by, "published_at": r.create_time,
                "words": f"published ({p.get('mode', '')}) by {r.created_by or 'someone'}"
                         + (f" on {r.create_time}" if r.create_time else "")
                         + (f"; {older}" if older else "")}
    if record and record.get("choice") == RECORD_WITHDRAWN:
        return {**base, "state": WITHDRAWN, "words": f"withdrawn by {record.get('author') or 'someone'}"
                                                      f" on {record.get('changed_at', '')}".rstrip()}
    return {**base, "state": NOT_PUBLISHED, "words": "not published to Egeria"}


def last_records(registry, slug: str) -> dict[str, dict]:
    """RE's latest publish or withdraw of each profile for this file system: {profile_id: {choice, author, changed_at}}."""
    out: dict[str, dict] = {}
    for e in registry.list_resource_scope_events("filesystem", slug):
        if e["kind"] == RECORD_KIND:
            out[e["locator"]] = {"choice": e.get("choice") or "", "author": e.get("author") or "",
                                 "changed_at": e.get("changed_at") or ""}
    return out


def record(registry, slug: str, profile_id: str, choice: str, *, author: str) -> None:
    registry.append_resource_scope_events("filesystem", slug, author=author, events=[
        {"locator": profile_id, "kind": RECORD_KIND, "choice": choice, "action": "set"}])


# ── zones: never create what would be hidden, never duplicate what cannot be seen ────────────────────────────────

def default_zones_of(account) -> list[str]:
    """The `defaultZones` of an Egeria user account (its `otherProperties`), which Egeria's access connector adds to
    the zones of everything the account creates. Raises AccessUnreadable when there is no account to read."""
    from resource_explorer import zone_access as za

    if not isinstance(account, dict):
        raise za.AccessUnreadable("no account was returned")
    other = account.get("otherProperties") or {}
    zones = other.get("defaultZones") if isinstance(other, dict) else None
    return [str(z) for z in zones if z] if isinstance(zones, list) else []


def zone_refusal(user_id: str, zones: list[str], *, what: str, control_for, account_for) -> str:
    """Why `user_id` may not create `what` in `zones`, or "" when they may. No zones: nothing is checked (every
    active user sees the element). Otherwise every zone must have a security control that grants READ (a zone with
    none hides the element from everyone, the survey engine included), and the person must be granted CREATE and READ
    in them (`zone_access.zone_grants`, the current connector rule), or a find that says "not found" could mean "not
    visible", and the create a duplicate."""
    from resource_explorer import zone_access as za

    zones = [z for z in zones or [] if z]
    try:
        added = sorted(set(default_zones_of(account_for())) - set(zones))
    except za.AccessUnreadable as exc:
        return f"your Egeria account could not be read to check the zones of {what} ({exc}). Nothing was created"
    if added:
        return (f"Egeria puts everything you create in your account's default zones ({', '.join(added)}), so {what} "
                f"would be in {_zone_words(zones + added)}, not {_zone_words(zones)}; people outside those zones could "
                "not see it and would make a second copy. Nothing was created; ask an Egeria administrator to "
                "publish it from an account with no default zones")
    if not zones:
        return ""
    try:
        hidden = [z for z in zones if za.security_list_for(control_for(z), za.READ_OPERATION) is None]
        if hidden:
            # A zone with no control grants no one, except the user whose userId is the zone's name (the access
            # connector's personal-zone rule, OpenMetadataAccessSecurityConnector :617-620, :1246).
            return (f"zone(s) {', '.join(hidden)} have no security control that grants reading, so {what} could be "
                    "seen only by a user whose userId is that zone's name: not by Egeria's survey engine, and not by "
                    "anyone else. Nothing was created")
        verdict = za.zone_grants(user_id, zones, control_for=control_for, account_for=account_for,
                                 operations=(za.CREATE_OPERATION, za.READ_OPERATION), creating=True)
    except za.AccessUnreadable as exc:
        return f"the zones of {what} could not be checked ({exc}). Nothing was created"
    if verdict.allowed:
        return ""
    return (f"{what} would be in zone(s) {', '.join(zones)}, which you cannot both create in and see, so Resource "
            f"Explorer cannot tell whether it already exists. Nothing was created; ask someone who can see "
            f"{', '.join(zones)} to publish it" + (f" ({verdict.why})" if getattr(verdict, "why", "") else ""))


# ── the gateway over pyegeria ────────────────────────────────────────────────────────────────────────────────────

class PyegeriaLayoutGateway:
    """pyegeria's typed layout calls (SchemaMaker, GovernanceOfficer), `egeria_lookup` for finds and
    `egeria_link_once` for every link, so no link is ever made twice. All as the person pressing."""

    def __init__(self, schema_maker, governance_officer, metadata_expert):
        self._sm = schema_maker
        self._go = governance_officer
        self._expert = metadata_expert

    @staticmethod
    def _call(what: str, fn, *args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except LayoutGatewayError:
            raise
        except Exception as exc:
            raise LayoutGatewayError(f"{what}: {' '.join(str(exc).split())[:300] or type(exc).__name__}") from exc

    def has_specification(self) -> bool | None:
        """Whether this Egeria has folder layout specifications (0583): True | False | None (could not tell)."""
        from pyegeria.core.async_runner import run_sync
        from pyegeria.core.egeria_layout_gate import async_specification_types_status

        return run_sync(async_specification_types_status(self._sm))

    def publish_specification(self, translation, *, rule_guid: str, bases: dict, zones: list[str]):
        """pyegeria's `publish_specification`, as the person pressing. The zones are always passed, the empty list
        included (no zones): a pyegeria without the zones option is refused, never published without them."""
        import inspect

        from pyegeria.layout.publish import publish_specification

        if "zones" not in inspect.signature(publish_specification).parameters:
            raise LayoutGatewayError("this pyegeria cannot set the zones of a layout specification; "
                                     "it needs pyegeria 6.3.16 or later")
        return self._call("publish the layout specification", publish_specification, self._sm, translation,
                          rule_guid=rule_guid or None, bases=dict(bases or {}), zones=list(zones or []))

    def find(self, qualified_name: str, type_name: str) -> str:
        from resource_explorer.egeria_lookup import (
            QualifiedNameAmbiguous,
            QualifiedNameTypeMismatch,
            guid_by_qualified_name,
        )

        try:
            return guid_by_qualified_name(self._expert, qualified_name, type_name=type_name) or ""
        except QualifiedNameAmbiguous as exc:
            raise NotVisible(f"more than one element holds this name ({exc})") from exc
        except QualifiedNameTypeMismatch as exc:
            raise NotVisible(f"an element of another type holds this name ({exc})") from exc
        except Exception as exc:
            raise LayoutGatewayError(f"look up {qualified_name}: {' '.join(str(exc).split())[:300]}") from exc

    @staticmethod
    def _body(props_class: str, type_name: str, props: dict, zones: list[str]) -> dict:
        from resource_explorer.egeria_identity import zone_membership_initial_classification

        properties = {"class": props_class, "typeName": type_name, **{k: v for k, v in props.items() if v}}
        # Zones ALWAYS explicit, the empty list included. Egeria's access connector still adds the creator's account
        # defaultZones (refused before any write by zone_refusal, and read back after the create by _once).
        return {"class": "NewElementRequestBody", "isOwnAnchor": True, "properties": properties,
                "initialClassifications": zone_membership_initial_classification(zones)}

    def create_layout(self, qualified_name, *, display_name, description, version, additional_properties, zones):
        from pyegeria.core.directory_layout import names

        body = self._body(names.DIRECTORY_SCHEMA_TYPE_PROPERTIES, names.DIRECTORY_SCHEMA_TYPE, {
            "qualifiedName": qualified_name, "displayName": display_name, "description": description,
            "versionIdentifier": version, "additionalProperties": additional_properties}, zones)
        return self._guid("create the layout", self._sm.create_directory_schema_type, qualified_name, body=body)

    def create_segment(self, parent_guid, position, segment, *, parent_is_schema_type, qualified_name, anchor_guid):
        return self._guid(
            f"create the segment {segment.get('namePattern')}", self._sm.create_path_segment, parent_guid, position,
            segment["segmentType"], segment["namePattern"], parent_is_schema_type=parent_is_schema_type,
            qualified_name=qualified_name, required=segment.get("required"), multiple=segment.get("multiple"),
            artifact_role=segment.get("artifactRole"), anchor_guid=anchor_guid)

    def read_layout(self, layout_guid):
        answer = self._call("read the layout", self._sm.get_directory_layout, layout_guid)
        if not isinstance(answer, dict):
            raise LayoutGatewayError(f"read the layout: not a layout ({str(answer)[:200]})")
        return answer

    def create_rule(self, qualified_name, *, display_name, mode, description, version, additional_properties, zones):
        from pyegeria.core.directory_layout import names

        body = self._body(names.LAYOUT_STANDARD_RULE_PROPERTIES, names.LAYOUT_STANDARD_RULE, {
            "qualifiedName": qualified_name, "displayName": display_name, "enforcementMode": mode,
            "description": description, "versionIdentifier": version,
            "additionalProperties": additional_properties}, zones)
        return self._guid("create the rule", self._go.create_layout_standard_rule, qualified_name, body=body)

    def _guid(self, what, fn, *args, **kwargs) -> str:
        guid = self._call(what, fn, *args, **kwargs)
        if not guid or not isinstance(guid, str):
            raise LayoutGatewayError(f"{what}: Egeria returned no GUID ({guid!r})")
        return guid

    def read_rule(self, rule_guid):
        from resource_explorer.egeria_absence import ABSENT, is_absent

        try:
            answer = self._go.get_governance_definition_by_guid(rule_guid, output_format="JSON")
        except Exception as exc:
            if is_absent(exc) == ABSENT:
                return None
            raise LayoutGatewayError(f"read the layout-standard rule: {' '.join(str(exc).split())[:300]}") from exc
        if isinstance(answer, dict):
            answer = answer.get("elementList") or answer.get("elements") or [answer]
        element = answer[0] if isinstance(answer, list) and answer else None
        if not isinstance(element, dict):
            raise LayoutGatewayError(f"read the layout-standard rule: an answer that is not an element ({str(answer)[:200]})")
        return _rule_from(element)

    def rule_implements(self, rule_guid, layout_guid):
        from resource_explorer.egeria_link_once import Unreadable, existing_links

        try:
            return bool(existing_links(self._expert, "ImplementedBy", rule_guid, RULE_END_IMPLEMENTED_BY, layout_guid))
        except Unreadable as exc:
            raise LayoutGatewayError(f"read the layout-standard rule's ImplementedBy: {exc}") from exc

    def link_implemented_by(self, rule_guid, layout_guid):
        self._link_once("ImplementedBy", rule_guid, RULE_END_IMPLEMENTED_BY, layout_guid,
                        lambda: self._go.link_design_to_implementation(rule_guid, layout_guid))

    def folder_rules(self, folder_guid):
        from resource_explorer.egeria_link_once import (
            Unreadable,
            _entry_element_guid,
            related_entries,
        )

        try:
            entries = related_entries(self._expert, "GovernedBy", folder_guid, FOLDER_END_GOVERNED_BY)
        except Unreadable as exc:
            raise LayoutGatewayError(f"read the folder's GovernedBy: {exc}") from exc
        out = []
        for e in entries:
            far = e.get("relatedElement") or e.get("element") or {}
            type_name = ((far.get("elementHeader") or {}).get("type") or {}).get("typeName") or ""
            if type_name and type_name != "LayoutStandardRule":
                continue
            guid = _entry_element_guid(e)
            rule = self.read_rule(guid) if guid else None
            if rule is not None and parse_rule_qualified_name(rule.qualified_name):
                out.append(rule)
        return out

    def governed_folders(self, rule_guid):
        from resource_explorer.egeria_link_once import (
            Unreadable,
            _entry_element_guid,
            related_entries,
        )

        try:
            return [g for g in (_entry_element_guid(e) for e in related_entries(
                self._expert, "GovernedBy", rule_guid, RULE_END_GOVERNED_BY)) if g]
        except Unreadable as exc:
            raise LayoutGatewayError(f"read the layout-standard rule's GovernedBy: {exc}") from exc

    def link_governed_by(self, folder_guid, rule_guid):
        body = {"class": "NewRelationshipRequestBody",
                "properties": {"class": "GovernedByProperties", "label": "layout"}}
        self._link_once("GovernedBy", rule_guid, RULE_END_GOVERNED_BY, folder_guid,
                        lambda: self._go.attach_governed_by_definition(folder_guid, rule_guid, body))

    def unlink_governed_by(self, folder_guid, rule_guid):
        self._call("detach the folder's GovernedBy", self._go.detach_governed_by_definition, folder_guid, rule_guid)

    def _content_status(self, rule_guid, status: str):
        from pyegeria.core.directory_layout import names

        body = {"class": "UpdateElementRequestBody", "mergeUpdate": True,
                "properties": {"class": names.LAYOUT_STANDARD_RULE_PROPERTIES, "typeName": names.LAYOUT_STANDARD_RULE,
                               "contentStatus": status}}
        self._call(f"mark the layout-standard rule {status}", self._go.update_governance_definition, rule_guid, body)

    def activate_rule(self, rule_guid):
        self._content_status(rule_guid, ACTIVE)

    def zones_of(self, guid) -> list[str]:
        from resource_explorer.zone_access import AccessUnreadable, EgeriaAccessReader

        try:
            return list(EgeriaAccessReader().element(guid).zones or [])
        except AccessUnreadable as exc:
            raise LayoutGatewayError(f"read the zones of {guid}: {exc}") from exc

    def _link_once(self, rel: str, read_guid: str, read_end: int, far_guid: str, create) -> None:
        from resource_explorer.egeria_link_once import link_once

        outcome = link_once(self._expert, relationship_type=rel, read_guid=read_guid, read_end=read_end,
                            far_guid=far_guid, what=f"{read_guid} to {far_guid}", create=create)
        if not outcome.linked:
            raise LayoutGatewayError(outcome.error or outcome.outcome)


def _rule_from(element: dict) -> RuleRead:
    header = element.get("elementHeader") or {}
    versions = header.get("versions") or {}
    props = element.get("properties") or {}
    return RuleRead(guid=str(header.get("guid") or ""), qualified_name=str(props.get("qualifiedName") or ""),
                    mode=str(props.get("enforcementMode") or ""),
                    content_status=str(props.get("contentStatus") or header.get("status") or ""),
                    created_by=str(versions.get("createdBy") or ""), create_time=str(versions.get("createTime") or ""),
                    updated_by=str(versions.get("updatedBy") or ""), update_time=str(versions.get("updateTime") or ""))


def egeria_gateway(identity=None) -> PyegeriaLayoutGateway:
    """The gateway as `identity` (default: the current principal, the signed-in person on a route)."""
    from pyegeria import MetadataExpert
    from pyegeria.omvs.governance_officer import GovernanceOfficer
    from pyegeria.omvs.schema_maker import SchemaMaker

    from resource_explorer.egeria_clients import current_principal, egeria_client

    clients = egeria_client(identity or current_principal(), purpose="layout publish")
    return PyegeriaLayoutGateway(clients.of(SchemaMaker), clients.of(GovernanceOfficer), clients.of(MetadataExpert))
