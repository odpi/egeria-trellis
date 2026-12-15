"""First index, asked first: the figures, a yes that names a repository, taking a yes back, and the progress list.

The work is queued through the run queue as kind `first_index` with the requester recorded (see `first_index.py`). This
router writes nothing else and starts nothing itself.
"""
from __future__ import annotations

import logging
import uuid

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from resource_explorer import first_index as fi
from resource_explorer.run_queue import requested_by as _requested_by

log = logging.getLogger(__name__)
router = APIRouter()


def _registry():
    from resource_explorer.registry import ProjectRegistry

    return ProjectRegistry()


@router.get("/ask")
def ask(slug: list[str] = Query(default_factory=list)) -> dict:
    """The figures the ask shows for these repositories. Measured ones say which survey and when; estimated ones are
    `null` (with the words "unknown until the first index") unless the indexed repositories hold enough to estimate from."""
    if not slug:
        raise HTTPException(status_code=400, detail="Name at least one repository (slug=...).")
    return fi.ask_figures(_registry(), list(dict.fromkeys(slug)))


class QueueBody(BaseModel):
    #: Each slug here is a yes that names it. The route queues exactly these and nothing else.
    slugs: list[str] = Field(min_length=1)
    #: One id for the dialog that asked; "" for the single-repository ask.
    batch_id: str = ""
    #: How many repositories the dialog offered (the "of 12").
    batch_total: int = 0
    #: "single" | "all" | "each": which button the person used.
    path: str = "single"


@router.post("/queue")
def queue(body: QueueBody) -> dict:
    """Queue first indexes for the named repositories. Each is its own run row, in the order given.

    A refused one (already indexed, already queued, unknown) comes back in `refused` with its sentence; the rest are
    queued regardless. So does one the person may not start work on, with the reason (status 403); the request is a 403
    only when that is the answer for every one. A request with nobody signed in is refused whole: a first index needs a
    person's recorded yes.
    """
    from resource_explorer.a2a_auth import caller
    from resource_explorer.egeria_roles import with_your_role
    from resource_explorer.workflows.egeria_work_access import all_refused_words
    from resource_explorer.zone_access import EgeriaAccessReader

    who = _requested_by()
    if not who.strip():
        raise HTTPException(status_code=401, detail=fi.NO_REQUESTER_REFUSAL)
    if body.path not in ("single", "all", "each"):
        raise HTTPException(status_code=400, detail="path must be 'single', 'all' or 'each'")
    registry = _registry()
    batch_id = body.batch_id or (str(uuid.uuid4()) if len(body.slugs) > 1 or body.path != "single" else "")
    queued, refused = [], []
    reader = EgeriaAccessReader()      # one press: controls and accounts read once
    for slug in dict.fromkeys(body.slugs):
        try:
            queued.append({"slug": slug, **fi.queue(registry, slug, requested_by=who, batch_id=batch_id,
                                                    batch_total=body.batch_total or len(body.slugs), path=body.path,
                                                    reader=reader)})
        except fi.FirstIndexRefused as exc:
            refused.append({"slug": slug, "reason": str(exc), "status": exc.status})
    log.info("first index: %s said yes to %d (refused %d), batch %s, path %s", who, len(queued), len(refused),
             batch_id or "-", body.path)
    not_permitted = [(r["slug"], r["reason"]) for r in refused if r["status"] == 403]
    who_can = with_your_role(fi.WHO_CAN, caller()) if not_permitted else ""
    if not_permitted and len(not_permitted) == len(refused) and not queued:
        raise HTTPException(status_code=403, detail=f"{all_refused_words(not_permitted)}. {who_can}")
    return {"queued": queued, "refused": refused, "batch_id": batch_id, "who_can": who_can}


@router.post("/withdraw/{run_id}")
def withdraw(run_id: str) -> dict:
    """Take a yes back: your own, or one on a repository you may start work on (else 403). Allowed only until the
    repository has started; after that nothing interrupts it (409)."""
    registry = _registry()
    refused = fi.withdraw_refusal(registry, registry.get_run(run_id), _requested_by())
    if refused is not None and refused.status != 404:      # 404 is the 409 below: the same words as no such run
        raise HTTPException(status_code=refused.status, detail=str(refused))
    if refused is not None or not fi.withdraw(registry, run_id):
        raise HTTPException(status_code=409, detail="That repository has already started indexing, or was never queued.")
    return {"run_id": run_id, "state": "withdrawn"}


@router.get("/progress")
def progress() -> dict:
    """The First indexing list: waiting, indexing, indexed, failed per repository, and "N of M done". From run rows."""
    return fi.progress(_registry())
