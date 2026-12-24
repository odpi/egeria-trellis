"""Which layout profiles a file system's owner chose, and the profile list they choose from (F1 step 2, stage A).

**The list comes from `trellis_layout`**: its shipped profiles (a new shipped profile appears here with no change to
Resource Explorer), then the install's own profiles from ONE folder, `layout.profiles_dir` in config.py (RE layout L1;
project owner's decision, 2026-12-09). Each carries its id, `source` (`shipped` or `user`, shown as "yours"), version,
status, what it applies to, whether it declares conformance rules (only those can be scored; the rest only recognise)
and one line of plain words (`configdata/layout_profile_words.yaml`, else a line derived from the profile itself: never
blank, never invented).

**Absence is never an answer.** A profile that does not load is listed with the recognizer's own reason and cannot be
chosen (shipped or not). One with rules that can't be checked (`uncheckable_words`) is listed with those rules, the
patterns they wait for and the fix, and cannot be chosen. A profile of the owner's own whose id is also shipped is
listed with both files named and cannot be chosen. The folder's state is said in words (`profiles_dir_state`): not set, set but missing, not a folder,
unreadable, or in use.

**The choice** is a signed, append-only `resource_scope_events` row of kind `fs_layout_profile` per profile
(locator = the profile id; choice `chosen`; a clear removes it), registered in `ProjectRegistry.OTHER_CHOICE_KINDS`
so it never counts as scope. The effective set is each locator's latest event. No DDL.

**Every save is validated here, against the list at the time of the save:** an unknown id (a composed `a,b` is unknown)
refuses the whole save with the list, and so does an id whose profile does not load; nothing is stored. Nothing in this
module calls Egeria.
"""
from __future__ import annotations

import functools
import os
from pathlib import Path

import yaml

KIND = "fs_layout_profile"
CHOICE = "chosen"
#: The most profiles chosen at once.
PROFILE_CAP = 5
WORDS_PATH = Path(__file__).resolve().parent / "configdata" / "layout_profile_words.yaml"


class ChoiceRefused(ValueError):
    """The save was refused; nothing was stored. `kind` is `unknown_profile_ids`, `unavailable_profile_ids` (listed, but its
    profile does not load: `reasons` says why, per id) or `invalid`; `unknown` lists the ids."""

    def __init__(self, message: str, *, kind: str = "invalid", unknown: list[str] | None = None,
                 reasons: dict[str, str] | None = None):
        super().__init__(message)
        self.kind = kind
        self.unknown = list(unknown or [])
        self.reasons = dict(reasons or {})


@functools.lru_cache(maxsize=1)
def _words_table() -> dict[str, str]:
    try:
        raw = yaml.safe_load(WORDS_PATH.read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        return {}
    return {str(k): str(v).strip() for k, v in raw.items() if isinstance(v, str) and v.strip()}


def declares_conformance(profile) -> bool:
    """Only a profile with a closed set, a required path or a content check can be scored; the others recognise."""
    return bool(profile.allowed_only or profile.required or profile.content_checks)


def words_for(profile) -> str:
    """The one line for a profile: the words file's, else the profile's own `description`, else derived from the profile
    ("applies to <x>"). Whether it checks
    conformance or recognises only is not in the line: the chooser says that once, from `declares_conformance`
    (fs-layout-profiles.js `data-fs-layout-mark`); W2b part 5 (G-6) found it said twice."""
    line = _words_table().get(profile.profile_id)
    if line:
        return line
    own = (getattr(profile, "description", "") or "").strip()
    if own:
        return own
    return f"applies to {profile.applies_to}"


def profiles_dir_setting() -> str:
    """The install's own layout profiles folder (`layout.profiles_dir`, LAYOUT_PROFILES_DIR), '' when not set."""
    from resource_explorer.config import get_config

    return get_config().layout.profiles_dir


def profiles_dir_state(profiles_dir: str | None = None) -> dict:
    """The folder's state, in words: `{state, path, words}`, `state` one of `not_set`, `missing`, `not_a_folder`,
    `unreadable` or `ok`. Never an empty list with no words."""
    d = profiles_dir_setting() if profiles_dir is None else profiles_dir
    if not d:
        return {"state": "not_set", "path": "",
                "words": "no user profiles directory set (LAYOUT_PROFILES_DIR): only the shipped profiles are listed"}
    p = Path(d)
    if not p.exists():
        return {"state": "missing", "path": d, "words": f"the user profiles directory {d} is set but does not exist"}
    if not p.is_dir():
        return {"state": "not_a_folder", "path": d, "words": f"the user profiles directory {d} is set but is not a folder"}
    try:
        next(iter(os.scandir(p)), None)
    except OSError as exc:
        return {"state": "unreadable", "path": d,
                "words": f"the user profiles directory {d} cannot be read: {exc.strerror or exc}"}
    return {"state": "ok", "path": d, "words": f"your own profiles are read from {d}"}


#: What a person who is not an admin reads in place of the host path of the install's profiles folder (W2b part 5, G-6).
PROFILES_DIR_UNNAMED = "this install's profiles folder"


def for_viewer(state: dict, available: list[dict], *, admin: bool) -> tuple[dict, list[dict]]:
    """The folder's state and the profile list as a viewer may read them. An admin reads them as they are. Anyone else
    never reads the host path of a profile folder (W2b part 5, G-6): `path` is blank, and each known folder (the install's,
    trellis's, pyegeria's shipped one: `known_folders`) is named in words wherever the state's words or a profile's own
    (`reason`, `note`, `shadowed_by`) held it."""
    if admin:
        return state, available
    folders = known_folders(state)

    def unnamed(text: str) -> str:
        return _replace_folders(text, folders, keep_words=True)

    shown_state = {**state, "path": "", "words": unnamed(str(state.get("words") or ""))}
    shown = [{**p, "path": "", "reason": unnamed(str(p.get("reason") or "")), "note": unnamed(str(p.get("note") or "")),
              "shadowed_by": [unnamed(str(x)) for x in p.get("shadowed_by") or []]} for p in available]
    return shown_state, shown


def trellis_profiles_dir() -> Path:
    """trellis's own layout profiles (trellis-layout's `TRELLIS_PROFILES_DIR`: this workspace's worktree names), listed
    after pyegeria's shipped ones and before the install's own folder."""
    from trellis_layout import TRELLIS_PROFILES_DIR

    return Path(TRELLIS_PROFILES_DIR)


def profile_dirs() -> list[str]:
    """The folders profiles are looked up in besides pyegeria's shipped ones: trellis's own, then the install's own when
    it is in use. What the fs_layout_conformance step is handed (the `layout_profile_dirs` read)."""
    state = profiles_dir_state()
    return [str(trellis_profiles_dir())] + ([state["path"]] if state["state"] == "ok" else [])


def uncheckable_rules(profile) -> list[dict]:
    """The profile's rules that no folder can ever come under: pyegeria's `uncheckable_rules`, each {rule_id, kind,
    patterns}, with `names`: each pattern as it is written. [] with a pyegeria that does not have it, as before."""
    try:
        from pyegeria.layout.grammar import uncheckable_rules as find
    except ImportError:
        return []
    written = {p.id: p.pattern for p in profile.path_grammar}
    return [{**r, "names": [written.get(i, "") for i in r["patterns"]]}
            for r in find(profile.path_grammar, profile.allowed_only, profile.required, profile.states)]


def uncheckable_words(rules: list[dict]) -> str:
    """Why a profile with such rules cannot be chosen, and what to change: '' when there are none."""
    if not rules:
        return ""
    waits = "; ".join(f"{r['rule_id']} needs the pattern " + " or ".join(
        f"{i} ({name})" if name else i for i, name in zip(r["patterns"], r["names"])) for r in rules)
    return (f"{'a rule' if len(rules) == 1 else f'{len(rules)} rules'} can't be checked, because no folder can be given the pattern "
            f"needed: {waits}. If the pattern repeats one of the layout this one extends, use that layout's own pattern id in the "
            f"rule. Otherwise, name the pattern in the `dirs` of the folder directly above it, and write the pattern as the whole "
            f"path from the top folder")


def _entry_dict(e) -> dict:
    p = e.profile
    source = e.source
    if source == "user" and Path(e.path).resolve().parent == trellis_profiles_dir().resolve():
        source = "trellis"                 # trellis's own profiles: not the owner's ("yours")
    never = uncheckable_words(uncheckable_rules(p)) if e.ok and p is not None else ""
    out = {"id": e.profile_id, "source": source, "path": str(e.path) if source == "user" else "", "ok": e.ok and not never,
           "reason": e.error or never}
    if p is None:
        out.update({"version": "", "status": "", "applies_to": "", "declares_conformance": False, "words": ""})
    else:
        out.update({"version": p.version, "status": p.status, "applies_to": p.applies_to,
                    "declares_conformance": declares_conformance(p), "words": words_for(p)})
    return out


def available_profiles(profiles_dir: str | None = None) -> list[dict]:
    """Every profile file: pyegeria's shipped ones, trellis's own (`source` trellis), then the install's own (when the
    folder is in use), each with `ok` and, when it does not load, `reason`. Nothing is skipped."""
    from trellis_layout.recognizer.layout_profile import available_profiles as listing

    state = profiles_dir_state(profiles_dir)
    extra = [str(trellis_profiles_dir())] + ([state["path"]] if state["state"] == "ok" else [])
    rows = [_entry_dict(e) for e in listing(extra)]
    return _mark_shadowed_shipped(rows)


def _mark_shadowed_shipped(rows: list[dict]) -> list[dict]:
    """Both sides of a clash are said: a user file whose id is also shipped is refused on its own row, and the SHIPPED row
    says so too (`shadowed_by` the user files, and a `note` in words). The shipped profile stays the one used, and can still
    be chosen. Every row has both keys ('' and [] when nothing reuses its id)."""
    user_paths: dict[str, list[str]] = {}
    for r in rows:
        if r["source"] == "user":
            user_paths.setdefault(r["id"], []).append(r["path"])
    for r in rows:
        theirs = user_paths.get(r["id"], []) if r["source"] == "shipped" else []
        r["shadowed_by"] = theirs
        r["note"] = (f"a profile of your own uses this id too ({', '.join(theirs)}); yours is refused, and this shipped profile is "
                     f"the one used" if theirs else "")
    return rows


def chosen(registry, slug: str) -> list[str]:
    """The ids currently chosen, sorted: each locator's latest event of this kind, kept when it is a set of `chosen`."""
    latest: dict[str, dict] = {}
    for e in registry.list_resource_scope_events("filesystem", slug):
        if e["kind"] == KIND:
            latest[e["locator"]] = e
    return sorted(loc for loc, e in latest.items() if e["action"] == "set" and e["choice"] == CHOICE)


def last_change(registry, slug: str) -> str:
    events = [e for e in registry.list_resource_scope_events("filesystem", slug) if e["kind"] == KIND]
    return events[-1]["changed_at"] if events else ""


def check(profile_ids) -> list[str]:
    """`profile_ids` as a clean list (duplicates folded, order kept), or ChoiceRefused. Validated against the list as it
    is now: an unknown id, or one whose profile does not load, refuses the save."""
    if not isinstance(profile_ids, list) or not all(isinstance(i, str) for i in profile_ids):
        raise ChoiceRefused("profile_ids must be a list of profile id strings")
    ids = list(dict.fromkeys(i.strip() for i in profile_ids))
    listed = available_profiles()
    usable = {p["id"] for p in listed if p["ok"]}
    unknown = [i for i in ids if i not in {p["id"] for p in listed}]
    if unknown:
        raise ChoiceRefused(f"unknown layout profile id(s): {', '.join(repr(i) for i in unknown)}",
                            kind="unknown_profile_ids", unknown=unknown)
    unusable = [i for i in ids if i not in usable]
    if unusable:
        reasons = {i: "; ".join(p["reason"] for p in listed if p["id"] == i and not p["ok"]) for i in unusable}
        raise ChoiceRefused("layout profile(s) that cannot be chosen: " + "; ".join(f"{i!r}: {r}" for i, r in reasons.items()),
                            kind="unavailable_profile_ids", unknown=unusable, reasons=reasons)
    if len(ids) > PROFILE_CAP:
        raise ChoiceRefused(f"at most {PROFILE_CAP} layout profiles can be chosen at once; {len(ids)} were sent")
    return ids


def known_folders(state: dict | None = None) -> dict[str, str]:
    """The folders a profile's file can be in, each with the words that name it: pyegeria's shipped profiles, trellis's
    own, and the install's own folder when one is set. Each as given and as resolved, without a trailing separator."""
    from pyegeria.layout import SHIPPED_DIR

    state = profiles_dir_state() if state is None else state
    out: dict[str, str] = {}
    for folder, words in ((SHIPPED_DIR, "pyegeria's shipped profiles"), (trellis_profiles_dir(), "trellis's profiles"),
                          (state.get("path") or "", PROFILES_DIR_UNNAMED)):
        if not folder:
            continue
        found = {str(folder)}
        try:
            found.add(str(Path(folder).resolve()))
        except OSError:
            pass
        out.update({x.rstrip("/\\"): words for x in found if x.rstrip("/\\")})
    return out


def _replace_folders(text: str, folders: dict[str, str], *, keep_words: bool) -> str:
    """Each known folder taken out of `text`, longest first (a folder inside another is matched before it): a path into
    it keeps only what is below the folder, and the folder alone becomes its words."""
    for folder in sorted(folders, key=len, reverse=True):
        for sep in ("/", "\\"):
            text = text.replace(folder + sep, f"{folders[folder]}/" if keep_words else "")
        text = text.replace(folder, folders[folder])
    return text


def without_folders(text: str) -> str:
    """`text` with every path into a known profile folder cut to the file's own name: a refusal names the profile file,
    never the folder it is in on this host."""
    return _replace_folders(text or "", known_folders(), keep_words=False)


def save(registry, slug: str, profile_ids, *, author: str) -> dict:
    """Replace the chosen set with `profile_ids` (validated first; an empty list clears it). Appends only the
    differences, in one call, so an unchanged save appends nothing. Returns `{chosen, added, removed}`."""
    ids = check(profile_ids)
    current = set(chosen(registry, slug))
    add = [i for i in ids if i not in current]
    drop = sorted(current - set(ids))
    events = ([{"locator": i, "kind": KIND, "choice": CHOICE, "action": "set"} for i in add]
              + [{"locator": i, "kind": KIND, "choice": "", "action": "clear"} for i in drop])
    if events:
        registry.append_resource_scope_events("filesystem", slug, author=author, events=events)
    return {"chosen": sorted(ids), "added": add, "removed": drop}
