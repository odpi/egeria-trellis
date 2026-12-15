"""Check for changes, by API (BRIEF-RE-CHANGE-CHECK, Addendum 1): the same code path as the CLI and the button.

- ``POST /api/v1/change-checks`` with ``{kind, slug, options}`` runs one check now (it is cheap and bounded) and returns
  the answer; with ``{work_list}`` or ``{investigation}`` it queues one check per member and returns the batch.
- ``GET /api/v1/change-checks/{id}``: one check's answer, a queued check's state, or a batch's summary.
- ``GET /api/v1/change-checks?kind=&slug=``: a resource's checks, newest first.

Signed in only: a signed-out caller gets 401 (#1261). Anyone signed in may check a resource; a work list or
investigation the caller cannot see is a 404, as everywhere else."""
from __future__ import annotations

import re

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field

from resource_explorer import change_check as cc

router = APIRouter()

SIGN_IN = "Sign in to check for changes."
_UUID = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


class CheckRequest(BaseModel):
    kind: str = ""
    slug: str = ""
    options: dict = Field(default_factory=dict)
    work_list: str = ""
    investigation: str = ""


def _actor() -> str:
    from resource_explorer.web.visibility import signed_in_user_id

    return signed_in_user_id(words=SIGN_IN)


def _registry():
    from resource_explorer.registry import ProjectRegistry

    return ProjectRegistry()


@router.post("")
@router.post("/")
def start_check(req: CheckRequest, request: Request) -> dict:
    actor = _actor()
    registry = _registry()
    given = [bool(req.kind or req.slug), bool(req.work_list), bool(req.investigation)]
    if sum(given) != 1:
        raise HTTPException(status_code=422, detail="give one of: kind and slug, work_list, or investigation")
    if req.work_list or req.investigation:
        return _start_batch(registry, request, req, actor)
    if not (req.kind and req.slug):
        raise HTTPException(status_code=422, detail="a check needs both kind and slug")
    try:
        return cc.run_check(registry, req.kind, req.slug, req.options, actor=actor)
    except cc.CheckRefused as exc:
        raise HTTPException(status_code=exc.status, detail=exc.words) from None


def _start_batch(registry, request: Request, req: CheckRequest, actor: str) -> dict:
    from resource_explorer.web.visibility import (
        visible_investigation_or_404,
        visible_work_list_or_404,
    )

    if req.options:
        raise HTTPException(status_code=422, detail="a batch checks each member with its kind's defaults: no options")
    if req.work_list:
        wl = visible_work_list_or_404(request, req.work_list, registry=registry)
        if wl is None:
            raise HTTPException(status_code=404, detail=f"No work list {req.work_list!r}.")
        kind = wl.get("stored_entity_type") or "repo"           # a member row's own kind wins ("mixed" lists)
        members = [(m.get("entity_type") or kind, m["entity_slug"]) for m in wl.get("members") or []]
        scope = f"work_list:{wl['slug']}"
    else:
        inv = visible_investigation_or_404(request, req.investigation, registry=registry)
        members = [(m["entity_type"], m["entity_slug"]) for m in registry.list_investigation_members(inv["slug"])]
        scope = f"investigation:{inv['slug']}"
    if not members:
        raise HTTPException(status_code=422, detail="nothing to check: it has no members")
    return cc.enqueue_batch(registry, members, actor=actor, scope=scope)


@router.get("")
@router.get("/")
def list_checks(kind: str, slug: str, limit: int = Query(50, ge=1, le=500)) -> dict:
    _actor()
    try:
        checks = cc.history(_registry(), kind, slug, limit=limit)
    except cc.CheckRefused as exc:
        raise HTTPException(status_code=exc.status, detail=exc.words) from None
    return {"kind": cc.normalise_kind(kind), "slug": slug, "checks": checks}


@router.get("/{check_id}")
def get_check(check_id: str) -> dict:
    _actor()
    if not _UUID.match(check_id or ""):
        raise HTTPException(status_code=404, detail=f"No check {check_id!r}.")
    registry = _registry()
    answer = cc.get_check(registry, check_id)
    if answer:
        return answer
    state = cc.queued_state(registry, check_id)
    if state:
        return state
    batch = cc.batch_summary(registry, check_id)
    if batch:
        return batch
    raise HTTPException(status_code=404, detail=f"No check {check_id!r}.")
