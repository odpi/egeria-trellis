"""Which layout profiles a file system's owner chose, and the profile list they choose from (F1 step 2, stage A).

**The list comes from `trellis_layout`** (its shipped profiles; a new shipped profile appears here with no change to
Resource Explorer). Each carries its id, version, status, what it applies to, whether it declares conformance rules
(only those can be scored; the rest only recognise) and one line of plain words (`configdata/layout_profile_words.yaml`,
else a line derived from the profile itself: never blank, never invented).

**The choice** is a signed, append-only `resource_scope_events` row of kind `fs_layout_profile` per profile
(locator = the profile id; choice `chosen`; a clear removes it), registered in `ProjectRegistry.OTHER_CHOICE_KINDS`
so it never counts as scope. The effective set is each locator's latest event. No DDL.

**Every save is validated here, against the list at the time of the save:** an unknown id (a composed `a,b` is unknown)
refuses the whole save with the list, and nothing is stored. Nothing in this module calls Egeria.
"""
from __future__ import annotations

import functools
from pathlib import Path

import yaml

KIND = "fs_layout_profile"
CHOICE = "chosen"
#: The most profiles chosen at once.
PROFILE_CAP = 5
WORDS_PATH = Path(__file__).resolve().parent / "configdata" / "layout_profile_words.yaml"


class ChoiceRefused(ValueError):
    """The save was refused; nothing was stored. `kind` is `unknown_profile_ids` or `invalid`; `unknown` lists the ids."""

    def __init__(self, message: str, *, kind: str = "invalid", unknown: list[str] | None = None):
        super().__init__(message)
        self.kind = kind
        self.unknown = list(unknown or [])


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
    """The one line for a profile: the words file's, else derived from the profile ("applies to <x> · checks conformance"
    or "· recognises only")."""
    line = _words_table().get(profile.profile_id)
    if line:
        return line
    return f"applies to {profile.applies_to} · " + ("checks conformance" if declares_conformance(profile) else "recognises only")


def available_profiles() -> list[dict]:
    """Every shipped profile, by id."""
    from trellis_layout.recognizer.layout_profile import SHIPPED_DIR, ProfileError, load_profile

    out = []
    for path in sorted(Path(SHIPPED_DIR).glob("*.yaml")):
        try:
            p = load_profile(path.stem, SHIPPED_DIR)
        except (ProfileError, OSError):
            continue          # a profile that does not load is not offered
        out.append({"id": p.profile_id, "version": p.version, "status": p.status, "applies_to": p.applies_to,
                    "declares_conformance": declares_conformance(p), "words": words_for(p)})
    return out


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
    """`profile_ids` as a clean list (duplicates folded, order kept), or ChoiceRefused. Validated against the shipped
    list as it is now."""
    if not isinstance(profile_ids, list) or not all(isinstance(i, str) for i in profile_ids):
        raise ChoiceRefused("profile_ids must be a list of profile id strings")
    ids = list(dict.fromkeys(i.strip() for i in profile_ids))
    known = {p["id"] for p in available_profiles()}
    unknown = [i for i in ids if i not in known]
    if unknown:
        raise ChoiceRefused(f"unknown layout profile id(s): {', '.join(repr(i) for i in unknown)}",
                            kind="unknown_profile_ids", unknown=unknown)
    if len(ids) > PROFILE_CAP:
        raise ChoiceRefused(f"at most {PROFILE_CAP} layout profiles can be chosen at once; {len(ids)} were sent")
    return ids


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
