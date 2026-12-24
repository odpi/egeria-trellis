"""The chat tool that proposes a RequestForAction. It writes nothing: a person confirms it (``chat_proposals``).

Kept out of ``agents.tools`` on purpose. That module is what the A2A surface exposes, where there is no person to
confirm (tests/test_zone_access_remaining_routes.py guards it). Only the in-app chat agents import this module; an
agent served over A2A is built with ``allow_writes = False`` and never gets the tool.
"""
from __future__ import annotations

from beeai_framework.tools import tool

_RFA_SUMMARY_MAX = 200
_RFA_DETAIL_MAX = 4000
_RFA_ANALYSIS_MAX = 200


class RfaRefused(ValueError):
    """Why this request may not be filed, in words."""


def _normalize_rfa_summary(summary: str) -> str:
    return " ".join(summary.lower().split())


def _existing_open_rfa(registry, slug: str, summary: str) -> str | None:
    """Entry id of a not-yet-completed RFA on this resource with the same summary, if any.

    Without this a retry loop, or two turns that reach the same conclusion, file the same request
    again and the drawer fills with duplicates a person must close one by one.
    """
    wanted = _normalize_rfa_summary(summary)
    overrides = registry.list_rfa_action_overrides()
    for entry in registry.list_activity(entity_slug=slug, operation="rfa", limit=500):
        for idx, ann in enumerate(entry.get("annotations") or []):
            text = ann.get("summary") or entry.get("summary") or ""
            if _normalize_rfa_summary(text) != wanted:
                continue
            override = overrides.get(f"{entry['id']}::{idx}")
            if override and override.get("rfa_status") == "completed":
                continue
            return entry["id"]
    return None


def _resource(registry, slug: str) -> tuple[str, str] | None:
    """(entity type, name) of a registered resource, or None."""
    proj = registry.get(slug)
    if proj:
        return "repo", proj.display_name or proj.slug
    db = registry.get_database(slug, allow_unreadable=True)
    if db:
        return "database", db.display_name or db.slug
    fs = registry.get_filesystem(slug)
    if fs:
        return "filesystem", fs.display_name or fs.slug
    return None


def check_rfa(registry, resource_slug: str, summary: str, detail: str = "", analysis_name: str = "", *,
              work_list=None, may_see=None) -> dict:
    """The request as it would be filed, or `RfaRefused`. Asked when chat proposes it and again when the person confirms.

    `work_list`: the ListScope of the chat it is raised from, if that is about a work list. `may_see`: whether the person
    may know about a row (`run_rights.Viewer.may_see_row`); None when no person is behind the call. A resource they may
    not see is refused in the words of one that does not exist."""
    from resource_explorer.work_list_chat import refusal_for_rfa

    # In a work-list chat an RFA names one member: never the list, never a resource off it (header/chat PR 2).
    refused = refusal_for_rfa(resource_slug, work_list)
    if refused:
        raise RfaRefused(refused.removeprefix("Error: "))
    summary, detail = (summary or "").strip(), (detail or "").strip()
    analysis_name = (analysis_name or "").strip() or "Agent Finding"
    if not summary:
        raise RfaRefused("summary must not be empty when filing a RequestForAction.")
    if len(summary) > _RFA_SUMMARY_MAX:
        raise RfaRefused(f"summary is {len(summary)} characters; keep it under {_RFA_SUMMARY_MAX} "
                         "and put the rest in detail.")
    if len(detail) > _RFA_DETAIL_MAX:
        raise RfaRefused(f"detail is {len(detail)} characters; the limit is {_RFA_DETAIL_MAX}.")
    if len(analysis_name) > _RFA_ANALYSIS_MAX:
        raise RfaRefused(f"analysis_name is {len(analysis_name)} characters; the limit is {_RFA_ANALYSIS_MAX}.")

    slug = registry._normalize_slug(resource_slug)
    found = _resource(registry, slug)
    if found is None or (may_see is not None and not may_see({"entity_type": found[0], "entity_slug": slug})):
        raise RfaRefused(f"'{resource_slug}' is not a registered repository, database or filesystem.")
    entity_type, entity_name = found
    existing = _existing_open_rfa(registry, slug, summary)
    if existing:
        raise RfaRefused(f"an open request for action with this summary already exists for {entity_type} '{slug}' "
                         f"(entry {existing}).")
    return {"resource_slug": slug, "entity_type": entity_type, "entity_name": entity_name, "summary": summary,
            "detail": detail, "analysis_name": analysis_name}


def propose_rfa(resource_slug: str, summary: str, detail: str = "", analysis_name: str = "", *,
                work_list=None, drafts: list | None = None) -> str:
    """Put a proposal on the turn's `drafts` and return the words for the model. Nothing is filed."""
    from resource_explorer import chat_proposals
    from resource_explorer.registry import ProjectRegistry
    from resource_explorer.run_rights import rows_for_the_person_asking

    registry = ProjectRegistry()
    try:
        shown = check_rfa(registry, resource_slug, summary, detail, analysis_name, work_list=work_list,
                          may_see=rows_for_the_person_asking(registry))
    except RfaRefused as exc:
        return f"Error: not proposed, {exc} Tell the user."
    draft = {"kind": chat_proposals.RFA, "key": [shown["resource_slug"], _normalize_rfa_summary(shown["summary"])],
             "shown": shown, "kept": {"asked": resource_slug, "work_list": work_list.slug if work_list is not None else ""}}
    if not chat_proposals.add_draft(drafts, draft):
        return f"Error: not proposed, this answer already has {chat_proposals.MOST_PER_TURN} proposals."
    return (
        f"PROPOSED, NOT FILED: a RequestForAction for {shown['entity_type']} '{shown['resource_slug']}': "
        f"{shown['summary']}\nIt is shown to the user with your answer. Only the user can file it, by pressing Add. "
        "Do not say it has been filed, and do not call this tool again for it."
    )


RFA_TOOL_DESCRIPTION = (
        "Propose a Request For Action (RFA) for a registered resource (repo, database, or filesystem) when an "
        "architectural gap, schema mismatch, missing documentation, or governance action item is discovered. summary "
        "is a concise title (max 200 chars); detail gives context/remediation steps; analysis_name is the category or "
        "origin. This files nothing: the user is shown the proposal with your answer and decides whether to add it. "
        "An open RFA with the same summary on the same resource is never duplicated."
)


def rfa_tool_for(agent):
    """The tool bound to THIS agent, which reads the turn's work list and drafts from the agent. Never from a ContextVar:
    a tool BeeAI runs on another thread would not see one, and the work-list check would be missed (review of
    header/chat PR 2)."""

    @tool(description=RFA_TOOL_DESCRIPTION)
    def create_rfa_from_finding(resource_slug: str, summary: str, detail: str = "", analysis_name: str = "") -> str:
        return propose_rfa(resource_slug, summary, detail, analysis_name,
                           work_list=getattr(agent, "_turn_work_list", None),
                           drafts=getattr(agent, "_turn_drafts", None))

    return create_rfa_from_finding
