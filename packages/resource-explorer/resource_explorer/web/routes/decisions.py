"""Reading the decision trace back (D0): ``GET /api/v1/decisions``, filtered and paged, under the roots' visibility.

Someone who cannot see an investigation sees none of its decisions (``decision_log.visible_to``, filtered in SQL). A
signed-out caller is refused (401). No screen reads this yet (D2 adds the history view)."""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Query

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
