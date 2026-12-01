"""The lab flag: a file system marked `lab_no_egeria` is surveyed by Resource Explorer only, and nothing is sent to Egeria
(BRIEF-RE-REACH-PROVENANCE-2026-11-30 (b); ERRATUM-1 of the survey-experiments brief).

Two layers, so neither a route nor a scheduled or CLI run can get past it:

1. The survey choice (`file_reach.fork_from_row`): an Egeria-led verdict reads LAB, RE-led.
2. Every Egeria write for a file system calls `refuse_if_lab` first (the surveyor's write methods, the native survey
   submit, registration with Egeria, the hybrid surveyor's forced publish). It raises `LabNoEgeria`; the web app answers
   it 409 with the words, wherever a route wrapped it.

Reads of Egeria, and cancelling an Egeria action already running, are not refused: they send nothing new.
"""
from __future__ import annotations

LAB_WORDS = "Lab: RE-led only; nothing is sent to Egeria"


class LabNoEgeria(Exception):
    """An Egeria write refused for a lab file system. `str()` is the sentence a person reads."""

    status_code = 409

    def __init__(self, what: str, slug: str = ""):
        self.what = what
        self.slug = slug
        super().__init__(f"{LAB_WORDS} · {what} not sent" if what else LAB_WORDS)


def is_lab(fs, registry=None) -> bool:
    """The flag, from the entity, and (when a registry is given) from the stored row too, so an entity read before the
    flag was set cannot slip a write through."""
    if fs is None:
        return False
    if getattr(fs, "lab_no_egeria", False) is True:      # only a real True (never a truthy stand-in)
        return True
    if registry is not None and isinstance(getattr(fs, "slug", None), str) and fs.slug:
        try:
            fresh = registry.get_filesystem(fs.slug)
        except Exception:  # noqa: BLE001 -- the entity's own flag already said no
            return False
        return getattr(fresh, "lab_no_egeria", False) is True if fresh is not None else False
    return False


def refuse_if_lab(fs, what: str, registry=None) -> None:
    """Raise LabNoEgeria when `fs` is a lab file system. `what` names the write ("attach root folder")."""
    if is_lab(fs, registry):
        raise LabNoEgeria(what, getattr(fs, "slug", "") or "")


def lab_words_for(registry, entity_type: str, slug: str, what: str) -> str:
    """The lab refusal for a resource named by type and slug ('' when it is not a lab file system)."""
    if entity_type != "filesystem" or registry is None:
        return ""
    get = getattr(registry, "get_filesystem", None)
    fs = get(slug) if get else None
    return str(LabNoEgeria(what, slug)) if is_lab(fs) else ""


def lab_in_chain(exc: BaseException | None) -> LabNoEgeria | None:
    """The LabNoEgeria that ended a request, when a route wrapped it (`raise HTTPException(...) from exc`, or raised
    while handling it). Bounded and cycle-safe, like the app's token-refusal walk."""
    seen: set = set()
    e = exc
    for _ in range(12):
        if e is None or id(e) in seen:
            return None
        if isinstance(e, LabNoEgeria):
            return e
        seen.add(id(e))
        e = e.__cause__ if e.__cause__ is not None else e.__context__
    return None
