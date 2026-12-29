"""The login that goes with an owner in Egeria (`Ownership.userIds`).

`Ownership.owner` is what people see. `Ownership.userIds` is the list of logins it stands for. RE writes both, and
never an empty list: with no login known, it writes no owner.

Owners RE wrote before it recorded logins have none. `missing_login` decides, for ONE element, whether RE can say that it
wrote the owner there and which login goes with it. Publish asks it when it meets such an owner again, and
`resource-explorer repair owner-logins` asks it for everything. The evidence it takes, strongest first:

* **RE's own record** of the Ownership it wrote on that element (databases: `catalogue_commit.owner_written`), when the
  element still says exactly that. When it says something else, somebody changed it since, and nothing else is asked.
* **`requestedBy`** in the element's own additional properties, which RE writes beside the owner, naming the same person.
* **RE's record of who published** the element (repositories and their survey reports), naming the same person.

"The same person" is the login itself, or the profile Egeria links to that login, in exactly the form RE writes.

What it cannot tell: whether somebody typed the same owner, in the same form, in Egeria after RE wrote it. The login
added is then still that same person's.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any, Iterable, Optional

log = logging.getLogger(__name__)

#: The text properties of an `Ownership` that RE writes.
OWNERSHIP_TEXT = ("owner", "ownerTypeName", "ownerPropertyName")

BY_RECORD = "Resource Explorer's record of the owner it wrote"
BY_REQUESTED_BY = "requestedBy names the same person"
BY_PUBLISHER = "Resource Explorer's record that this person published it"

NO_OWNER = "no owner recorded"
SEVERAL = "more than one owner recorded"
HAS_LOGINS = "the owner already names its logins"
EMPTY_LIST = "the owner has an empty list of logins, which Resource Explorer never writes"
CHANGED_SINCE = "the owner was changed after Resource Explorer wrote it"
NO_EVIDENCE = "nothing shows that Resource Explorer wrote this owner"
NO_LOGIN_FOR_RECORD = "Resource Explorer wrote this owner, but no login is known for it"

NO_LOGIN_KNOWN = "no login is known, so no owner was recorded"
LOGIN_ADDED = "the owner's login was added"


class NoLoginKnown(ValueError):
    """Neither the owner nor the person publishing has a login RE knows: no owner is written."""

    def __init__(self) -> None:
        super().__init__(NO_LOGIN_KNOWN)


class LoginUnreadable(RuntimeError):
    """Egeria could not say whether a name is a login. Nothing is written on a guess."""


@dataclass(frozen=True)
class Owned:
    """One element's `Ownership`. `user_ids` None: it has no such list; `[]`: an empty one, which RE never writes."""

    text: dict = field(default_factory=dict)
    user_ids: Optional[list] = None


@dataclass(frozen=True)
class Missing:
    """What `missing_login` decided. `login` "" = leave the owner as it is, and `reason` says why."""

    login: str = ""
    evidence: str = ""
    reason: str = ""
    owner: dict = field(default_factory=dict)

    def body(self) -> dict:
        """The same owner, with the login."""
        from resource_explorer.egeria_identity import ownership_body

        return ownership_body(*(self.owner.get(k, "") for k in OWNERSHIP_TEXT), user_ids=[self.login])


def owned_by(element: Any) -> Optional[Owned]:
    """The element's `Ownership`, or None when it has none. Raises when it cannot be read, or there are several."""
    from resource_explorer.catalogue_gateway import (
        GatewayError,
        _ownership_properties,
        _ownership_text,
        classifications_named,
        recorded_owner,
    )
    from resource_explorer.zone_access import AccessUnreadable, _string_array

    if recorded_owner(element) is None:
        return None
    found = classifications_named(element, "Ownership")
    if len(found) != 1:
        raise GatewayError(SEVERAL)
    try:
        users = _string_array(found[0], "userIds")
    except AccessUnreadable as exc:
        raise GatewayError(f"the owner's logins could not be read ({exc})") from exc
    if users is None:
        props = _ownership_properties(found[0])
        if any((props.get(where) or {}).get("userIds") is not None for where in ("propertyValueMap", "propertiesAsStrings")
               ) or props.get("userIds") is not None:
            users = []
    return Owned({k: _ownership_text(found[0], k) for k in OWNERSHIP_TEXT}, users)


def same_as_written(owned: Optional[Owned], written: Optional[dict]) -> bool:
    """Whether this is exactly the Ownership RE recorded writing: owner, type, property name and logins. A record made
    before RE wrote logins has none, and then the element must have none either."""
    if owned is None or not written or not written.get("owner"):
        return False
    return (all(owned.text[k] == str(written.get(k) or "") for k in OWNERSHIP_TEXT)
            and (owned.user_ids is None if not written.get("userIds")
                 else sorted(owned.user_ids or []) == sorted(written["userIds"])))


def known_login(name: str) -> bool:
    """Whether `name` is somebody's login: Egeria has a user identity, or an account, with exactly that userId. Raises
    `LoginUnreadable` when the identities could not be read. An account that could not be read is only less to go on."""
    from resource_explorer.egeria_actors import ownership_for_person

    name = (name or "").strip()
    if not name:
        return False
    shape = ownership_for_person(name)
    if shape.known:
        return True
    if shape.note:
        raise LoginUnreadable(shape.note)
    try:
        from resource_explorer.zone_access import EgeriaAccessReader

        account = EgeriaAccessReader().account(name)
    except Exception as exc:  # noqa: BLE001 - see above
        log.info("egeria: could not ask whether %r has an account: %s: %s", name, type(exc).__name__, exc)
        return False
    return bool(account) and str(account.get("userId") or "") == name


def login_for(owner: str, publisher: str) -> str:
    """The login that goes with an owner typed on Context: the owner's own when it is one, else the publisher's (a team
    has none). Raises `NoLoginKnown`, and `LoginUnreadable`."""
    owner, publisher = (owner or "").strip(), (publisher or "").strip()
    if owner and (owner == publisher or known_login(owner)):
        return owner
    if not publisher:
        raise NoLoginKnown()
    return publisher


def _names(owned: Owned, person: str) -> bool:
    """Whether this Ownership is what RE writes for `person`. Raises `LoginUnreadable` when their profile could not be
    read and only that would tell."""
    from resource_explorer.egeria_actors import (
        USER_ID_OWNER_PROPERTY,
        USER_ID_OWNER_TYPE,
        ownership_for_person,
    )

    text = tuple(owned.text[k] for k in OWNERSHIP_TEXT)
    if text == (person, USER_ID_OWNER_TYPE, USER_ID_OWNER_PROPERTY):
        return True
    if text[1:] == (USER_ID_OWNER_TYPE, USER_ID_OWNER_PROPERTY):
        return False                              # another login, or a typed name: no profile can match it
    shape = ownership_for_person(person)
    if shape.note:
        raise LoginUnreadable(shape.note)
    return text == (shape.owner, shape.owner_type_name, shape.owner_property_name)


def missing_login(element: Any, *, written: Optional[dict] = None, written_by: str = "",
                  published_by: Iterable[str] = ()) -> Missing:
    """See the module's text. `written`: RE's last record of the owner it wrote here, and `written_by` who published
    then. `published_by`: who RE recorded publishing it. Raises `GatewayError` / `LoginUnreadable` when it cannot tell."""
    from resource_explorer.egeria_identity import _read_additional_properties

    owned = owned_by(element)
    if owned is None:
        return Missing(reason=NO_OWNER)
    if owned.user_ids is not None:
        return Missing(reason=HAS_LOGINS if owned.user_ids else EMPTY_LIST, owner=owned.text)
    if written and written.get("owner"):
        if not same_as_written(owned, written):
            return Missing(reason=CHANGED_SINCE, owner=owned.text)
        try:
            return Missing(login_for(owned.text["owner"], written_by), BY_RECORD, owner=owned.text)
        except NoLoginKnown:
            return Missing(reason=NO_LOGIN_FOR_RECORD, owner=owned.text)
    try:
        asked = str(_read_additional_properties(element).get("requestedBy") or "").strip()
    except ValueError:
        asked = ""                                # no properties to read: no evidence there
    if asked and _names(owned, asked):
        return Missing(asked, BY_REQUESTED_BY, owner=owned.text)
    for person in dict.fromkeys(p.strip() for p in published_by if p and p.strip()):
        if _names(owned, person):
            return Missing(person, BY_PUBLISHER, owner=owned.text)
    return Missing(reason=NO_EVIDENCE, owner=owned.text)


#: RE's rows that say a survey report went to Egeria: the report is `element_guid`, the repository `target_guid`.
REPORT_ROWS = ("report_published", "report_sent")


def publishers_of(registry, slug: str, element_guid: str) -> list[str]:
    """Who RE recorded publishing this repository or this survey report of it, newest first."""
    rows = registry.list_catalogue_commit_proofs(slug) if registry is not None and slug else []
    return list(dict.fromkeys(
        str(r["recorded_by"]) for r in reversed(rows) if element_guid and r.get("recorded_by")
        and (r.get("target_guid") == element_guid
             or (r.get("element_guid") == element_guid and r.get("proof") in REPORT_ROWS))))
