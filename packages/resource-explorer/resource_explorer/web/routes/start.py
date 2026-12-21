"""T71-4: the Start page's reads. `GET /api/start` lists the cards; `GET /api/start/{kind}/{slug}` fills one.

The list is cheap (one query per kind), so the page draws at once; each card then fetches its own detail, and fills
in when that comes back (rule C3: nothing waits for the slowest number). Both are reads only, from existing readers
(`resource_explorer.start_summary`); there is no store of their own.

The current investigation is kept in the browser (app.js `re_current_investigation`), so the list takes it as
`?investigation=`. It is checked as the signed-in caller sees it: an investigation the caller may not see is a 404 in
the same words as one that does not exist (TR-147, `web/visibility.py`).
"""
from __future__ import annotations

import asyncio

from fastapi import APIRouter, HTTPException, Request

router = APIRouter()  # prefix/tags applied in web/app.py


def _list(request: Request, investigation: str) -> dict:
    from resource_explorer import start_summary
    from resource_explorer.registry import ProjectRegistry

    registry = ProjectRegistry()
    members = None
    if investigation:
        from resource_explorer.web.visibility import visible_investigation_or_404

        visible_investigation_or_404(request, investigation, registry=registry)
        members = registry.list_investigation_members(investigation)
    from resource_explorer.a2a_auth import caller

    user_id = (getattr(caller(), "user_id", "") or "").strip() or None
    got = start_summary.cards(registry, user_id=user_id, members=members)
    return {"investigation": investigation or None, **got,
            "unread_words": [f"{start_summary.KIND_PLURAL[k].capitalize()} could not be listed, so none are shown here."
                             for k in got["unread"]],
            "scope_words": "this investigation's resources" if investigation else "every resource you can see"}


@router.get("")
@router.get("/")
async def list_start_cards(request: Request, investigation: str = "") -> dict:
    """The cards in scope: what each resource is. Off the event loop, as the other list routes are."""
    return await asyncio.to_thread(_list, request, investigation.strip())


def _start_refusal(entity_type: str, slug: str) -> str:
    """Why the caller may not start a survey of this resource, or "": the same decision the run routes make."""
    from resource_explorer.registry import ProjectRegistry
    from resource_explorer.a2a_auth import caller
    from resource_explorer.workflows.curate import resource_access

    d = resource_access(ProjectRegistry(), entity_type, slug, "start_action")
    if d.allowed:
        return ""
    if not (getattr(caller(), "user_id", "") or "").strip():
        return "Sign in to start a survey of it."
    return d.reason or "You may not start a survey of it."


@router.get("/{kind}/{slug}")
async def get_start_card(kind: str, slug: str) -> dict:
    """One card's numbers, status line, needs-you lines, button and in-flight state."""
    from resource_explorer import start_summary
    from resource_explorer.registry import ProjectRegistry

    if kind not in start_summary.KINDS:
        raise HTTPException(status_code=404, detail=f"No resource kind {kind!r}.")
    from resource_explorer.a2a_auth import caller

    # T71-8b: the signed-in person decides whether a refusal's next action (taking it out of their own private
    # investigation) is theirs to take. Nobody signed in: nobody's.
    viewer_id = (getattr(caller(), "user_id", "") or "").strip()
    got = await asyncio.to_thread(start_summary.card, ProjectRegistry(), kind, slug, viewer_id=viewer_id,
                                  start_refusal=_start_refusal)
    if got is None:
        raise HTTPException(status_code=404, detail=f"No {kind} {slug!r}.")
    return got


@router.get("/{kind}/{slug}/press")
async def get_start_press(kind: str, slug: str) -> dict:
    """What this card's Survey again or Match would run, what it takes, and whether the caller may start it (Home's group
    press, `start_press`). Starts nothing."""
    from resource_explorer import start_press, start_summary
    from resource_explorer.registry import ProjectRegistry
    from resource_explorer.web.visibility import signed_in_user_id

    if kind not in start_summary.KINDS:
        raise HTTPException(status_code=404, detail=f"No resource kind {kind!r}.")
    viewer_id = signed_in_user_id(words="Sign in to start a survey.")

    def read() -> dict | None:
        registry = ProjectRegistry()
        got = start_summary.card(registry, kind, slug, viewer_id=viewer_id)
        return got and start_press.press(registry, kind, slug, got, start_refusal=_start_refusal)

    got = await asyncio.to_thread(read)
    if got is None:
        raise HTTPException(status_code=404, detail=f"No {kind} {slug!r}.")
    return got


@router.post("/{kind}/{slug}/waits/{wait_id}/withdraw")
async def withdraw_publish_wait(kind: str, slug: str, wait_id: str) -> dict:
    """Withdraw one publish wait (`publish_waits`): the person it ran as, the owner it waits for, or an admin
    or curator. Writes the close row beside the wait; nothing is deleted. 404 when the wait is not open; 403 with
    words when the caller may not."""
    from resource_explorer import publish_waits, start_summary
    from resource_explorer.a2a_auth import caller
    from resource_explorer.registry import ProjectRegistry

    if kind not in start_summary.KINDS or kind == "open_data":
        raise HTTPException(status_code=404, detail=f"No publish waits for kind {kind!r}.")
    try:
        row_id = await asyncio.to_thread(publish_waits.withdraw, ProjectRegistry(), start_summary.ENTITY_TYPE[kind],
                                         slug, wait_id, caller())
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc))
    except publish_waits.NotYours as exc:
        raise HTTPException(status_code=403, detail=str(exc))
    return {"withdrawn": wait_id, "activity_id": row_id}
