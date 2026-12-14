"""What the screens ask before they offer Remove: the server's own answer (``resource_rights.removal_refusal``).

The screen hides or disables Remove with these words; the removal route asks again, and stays the gate."""
from __future__ import annotations

from fastapi import APIRouter

router = APIRouter()


@router.get("/{entity_type}/{slug}/removal")
def removal(entity_type: str, slug: str) -> dict:
    """``{"refusal": words}``: why this caller may not remove the resource, or "" when they may."""
    from resource_explorer.registry import ProjectRegistry
    from resource_explorer.resource_rights import removal_refusal

    return {"refusal": removal_refusal(ProjectRegistry(), entity_type, slug)}
