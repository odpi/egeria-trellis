"""Reading the decision trace back (D0): ``GET /api/v1/decisions``, filtered and paged, under the roots' visibility;
and ``POST /api/v1/decisions/{id}/reason``, a reason added to a choice by the person who made it.

Someone who cannot see an investigation sees none of its decisions (``decision_log.visible_to``, filtered in SQL). A
signed-out caller is refused (401). No screen reads this yet (D2 adds the history view)."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel

from resource_explorer import decision_log

router = APIRouter()


@router.get("")
@router.get("/")
def list_decisions(root_type: str = "", root_slug: str = "", entity_type: str = "", entity_slug: str = "",
                   actor: str = "", since: str = "", limit: int = Query(100, ge=1, le=1000),
                   offset: int = Query(0, ge=0)) -> dict:
    """``{"decisions": [...], "limit", "offset"}``, newest first. Each row's ``offer`` and ``choice`` are parsed JSON."""
    from resource_explorer.a2a_auth import caller
    from resource_explorer.registry import ProjectRegistry

    identity = caller()
    if identity is None or identity.auth_source == "anonymous" or not identity.user_id:
        # Signed out resolves to the shared identity, which sees every investigation by design: not for this read.
        raise HTTPException(status_code=401, detail="Sign in to read the decision trace.")
    rows = decision_log.list_decisions(ProjectRegistry(), root_type=root_type, root_slug=root_slug,
                                       entity_type=entity_type, entity_slug=entity_slug, actor=actor, since=since,
                                       limit=limit, offset=offset)
    return {"decisions": rows, "limit": limit, "offset": offset}


class LateReason(BaseModel):
    reason: str = ""


@router.post("/{decision_id}/reason")
def add_reason(decision_id: str, body: LateReason, request: Request) -> dict:
    """Add the reason to a disposition already saved without one: on that decision, not a new one. Only the person who
    made the choice, only once. Answers ``{decision_id, reason, reason_state, reason_words}``; a refusal changes nothing
    and does not repeat the reason."""
    from resource_explorer import disposition_reasons
    from resource_explorer.a2a_auth import caller
    from resource_explorer.registry import ProjectRegistry

    identity = caller()
    if identity is None or identity.auth_source == "anonymous" or not identity.user_id:
        raise HTTPException(status_code=401, detail="Sign in to add a reason to a choice you made.")
    if {"rationale", "reason"} & set(request.query_params):
        raise HTTPException(status_code=400, detail="Send the reason in the request body, not in the address. "
                                                    "Nothing was changed.")
    try:
        return disposition_reasons.add(ProjectRegistry(), decision_id, body.reason, identity.user_id)
    except disposition_reasons.ReasonRefused as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from None
    except disposition_reasons.ReasonNotAdded as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from None
