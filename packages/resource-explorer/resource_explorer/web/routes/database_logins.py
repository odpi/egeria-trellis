"""Named logins of a database: list, save, share, remove. The rules are `resource_explorer/database_logins.py`'s.

* ``GET    /api/databases/{slug}/logins``: the ones this person may use (their own, and shared ones), and what to say before saving one
  on a Resource Explorer with no encryption key;
* ``POST   /api/databases/{slug}/logins``: test, then keep it for this person alone;
* ``PUT    /api/databases/{slug}/logins/{login_id}/shared``: share it with everyone who can run a survey on the database, or stop;
* ``DELETE /api/databases/{slug}/logins/{login_id}``: remove it.

No answer carries a password. A person who isn't signed in has no logins (the list is empty; the rest are a 401). Another person's
private login answers as one that does not exist.
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from resource_explorer import database_logins

router = APIRouter()


class NewLogin(BaseModel):
    name: str = Field(default="", max_length=200)
    user: str = Field(default="", max_length=128)
    password: str = Field(default="", max_length=1024, repr=False)
    purpose: str = Field(default="", max_length=400)


class Shared(BaseModel):
    shared: bool


def _open(slug: str, *, signed_in: bool):
    """(registry, database, person)."""
    from resource_explorer.registry import ProjectRegistry
    from resource_explorer.run_queue import requested_by

    person = requested_by() or ""
    if signed_in and not person:
        raise HTTPException(status_code=401, detail=database_logins.SIGN_IN)
    registry = ProjectRegistry()
    db = registry.get_database(slug, allow_unreadable=True)
    if not db:
        raise HTTPException(status_code=404, detail=f"Database '{slug}' not found")
    return registry, db, person


def _may_run(registry, slug: str) -> None:
    from resource_explorer.web.routes.curate import require_resource_write

    require_resource_write(registry, "database", slug, "start_action")      # the run routes' own rule


def _said(exc: database_logins.LoginRefused) -> HTTPException:
    return HTTPException(status_code=exc.status, detail=str(exc))


@router.get("/{slug}/logins")
def list_logins(slug: str) -> dict:
    registry, db, person = _open(slug, signed_in=False)
    return {"signed_in": bool(person), "logins": database_logins.list_for(registry, db, person),
            "cannot_save": database_logins.cannot_save() if person else ""}


@router.post("/{slug}/logins", status_code=201)
def save_login(slug: str, body: NewLogin) -> dict:
    registry, db, person = _open(slug, signed_in=True)
    _may_run(registry, slug)
    try:
        return database_logins.save(registry, db, person, body.name, body.user, body.password, purpose=body.purpose)
    except database_logins.LoginRefused as exc:
        raise _said(exc) from None


@router.put("/{slug}/logins/{login_id}/shared")
def share_login(slug: str, login_id: str, body: Shared) -> dict:
    registry, db, person = _open(slug, signed_in=True)
    if body.shared:                         # to stop sharing, or to remove one's own, needs no right on the database
        _may_run(registry, slug)
    try:
        return database_logins.set_shared(registry, db, person, login_id, body.shared)
    except database_logins.LoginRefused as exc:
        raise _said(exc) from None


@router.delete("/{slug}/logins/{login_id}")
def remove_login(slug: str, login_id: str) -> dict:
    registry, db, person = _open(slug, signed_in=True)
    try:
        database_logins.remove(registry, db, person, login_id)
    except database_logins.LoginRefused as exc:
        raise _said(exc) from None
    return {"removed": True}
