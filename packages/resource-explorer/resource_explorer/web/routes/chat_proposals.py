"""A person's answer to what chat proposed (`resource_explorer/chat_proposals.py`):

* ``POST /api/chat-proposals/{id}/add``: write it, once;
* ``POST /api/chat-proposals/{id}/close``: not now.

Neither takes any text: what is written is what was stored when the proposal was shown. Only the person it was made for may
answer it; to anyone else it does not exist.
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException

from resource_explorer import chat_proposals
from resource_explorer.web.visibility import signed_in_user_id

router = APIRouter()
SIGN_IN = "Sign in to add this."


@router.post("/{proposal_id}/add")
def add_proposal(proposal_id: str) -> dict:
    from resource_explorer.a2a_auth import caller
    from resource_explorer.registry import ProjectRegistry
    from resource_explorer.run_rights import Viewer

    person, registry = signed_in_user_id(words=SIGN_IN), ProjectRegistry()
    try:
        return chat_proposals.add(registry, proposal_id, person, Viewer(registry, caller()))
    except chat_proposals.ProposalRefused as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from None


@router.post("/{proposal_id}/close")
def close_proposal(proposal_id: str) -> dict:
    from resource_explorer.registry import ProjectRegistry

    person = signed_in_user_id(words=SIGN_IN)
    try:
        return chat_proposals.close(ProjectRegistry(), proposal_id, person)
    except chat_proposals.ProposalRefused as exc:
        raise HTTPException(status_code=exc.status, detail=str(exc)) from None
