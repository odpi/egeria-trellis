"""Who may use each of RE's web routes. A route that is not here fails, so a new one is a decision and not an accident.

Each route is in one list. The checks below hold the lists to the code as far as reading it can: a route said to need a
right, or to leave out what is private, must call something that asks. What a check decides is the business of its own tests.
"""
from __future__ import annotations

import inspect
import re
import sys

#: No sign-in: exactly what the sign-in policy lets through.
PUBLIC = """
GET /
GET /api/auth/defaults
POST /api/auth/login
POST /api/auth/logout
GET /api/auth/me
GET /api/auth/policy
POST /api/auth/portal
GET /health
GET /health/ready
GET /next
"""

#: Anyone signed in.
SIGNED_IN = """
GET /admin/feedback
POST /api/activity/look-change
GET /api/admin/repair/repos/{slug}/drift
GET /api/admin/repair/repos/{slug}/memberships
POST /api/aliases/
DELETE /api/aliases/{alias}
GET /api/aliases/{slug}
GET /api/analyses/annotation-types
POST /api/analyses/annotation-types
DELETE /api/analyses/annotation-types/{type_name}
GET /api/analyses/annotation-types/{type_name}
PUT /api/analyses/annotation-types/{type_name}
GET /api/analyses/annotation-types/{type_name}/usage
GET /api/analyses/facts
GET /api/analyses/facts/{slug}
GET /api/analyses/facts/{slug}/answer
GET /api/analyses/perspectives
GET /api/analyses/question-catalog
POST /api/analyses/question-catalog/questions
POST /api/analyses/question-catalog/questions/retire
GET /api/analyses/{analysis_id}/cost
GET /api/analyses/{resource_type}
GET /api/analytics/curation-coverage-tile/{entity_type}/{slug}
GET /api/analytics/curation-coverage/{resource_type}/{slug}
GET /api/api-reference/{slug}
GET /api/api-reference/{slug}/operations
GET /api/automate/subscriptions
POST /api/automate/subscriptions
POST /api/automate/subscriptions/{subscription_id}/activate
POST /api/automate/subscriptions/{subscription_id}/deactivate
GET /api/bootstrap/price/{batch_id}
GET /api/bootstrap/status
GET /api/catalogue-scope/{slug}
GET /api/catalogue-scope/{slug}/commit-preview
GET /api/catalogue-scope/{slug}/commits
GET /api/catalogue-scope/{slug}/commits/latest
GET /api/catalogue-scope/{slug}/commits/{curation_id}
GET /api/catalogue-scope/{slug}/history
GET /api/catalogue-scope/{slug}/new-since
POST /api/catalogue-scope/{slug}/read-back
POST /api/context/compile
GET /api/context/{entity_type}/{slug}
PATCH /api/context/{entity_type}/{slug}/answer
GET /api/context/{entity_type}/{slug}/enrichment-analyses
PATCH /api/context/{entity_type}/{slug}/field
GET /api/curate/blueprint-verdicts/{entity_type}/{slug}
GET /api/curate/component-verdicts/{entity_type}/{slug}
GET /api/curate/component-verdicts/{entity_type}/{slug}/history
GET /api/curate/egeria-state/{entity_type}/{slug}
POST /api/curate/feedback/{entity_type}/{slug}
DELETE /api/curate/notes/{note_id}
GET /api/curate/tags
GET /api/curate/tags-detail/{entity_type}/{slug}
GET /api/curate/tags/{tag}/resources
GET /api/databases/
POST /api/databases/_test-connection
POST /api/databases/register
GET /api/databases/{slug}/credential-drift
GET /api/databases/{slug}/diff
GET /api/databases/{slug}/egeria-surveys
GET /api/databases/{slug}/egeria-surveys/{report_guid}/annotations
GET /api/databases/{slug}/glossary-review
GET /api/databases/{slug}/questions
GET /api/databases/{slug}/registration
GET /api/databases/{slug}/review
GET /api/databases/{slug}/schema-inventory-tree
GET /api/databases/{slug}/survey-results
GET /api/databases/{slug}/survey-results/boards
GET /api/databases/{slug}/surveys
GET /api/databases/{slug}/value-profile
GET /api/databases/{slug}/value-profile/{schema}/{table}
GET /api/databases/{slug}/views
GET /api/db-servers/
POST /api/db-servers/_discover-inline
POST /api/db-servers/_test-inline
POST /api/db-servers/register
GET /api/db-servers/{slug}
POST /api/db-servers/{slug}/add-database
POST /api/db-servers/{slug}/run
POST /api/diagrams/graphviz
POST /api/diagrams/mermaid
POST /api/discovery/candidates.csv
POST /api/discovery/disposition
GET /api/discovery/disposition-history
GET /api/discovery/disposition-history/{entity_type}/{slug}
POST /api/discovery/disposition/depth-offer
GET /api/discovery/disposition/{entity_type}/{slug}
POST /api/discovery/disposition/{entity_type}/{slug}
GET /api/discovery/foundations
POST /api/discovery/from-file/import
POST /api/discovery/from-file/preview
POST /api/discovery/from-list
POST /api/discovery/import
GET /api/discovery/inventory.csv
GET /api/discovery/quick-list-sources
POST /api/discovery/search
GET /api/discovery/sources
POST /api/discovery/sources
POST /api/discovery/sources/{slug}/refresh
POST /api/discovery/sources/{slug}/refresh-apply
POST /api/discovery/sources/{slug}/run
POST /api/discovery/working-set
GET /api/doc-sources/{entity_type}/{slug}
POST /api/doc-sources/{entity_type}/{slug}/{source_id}/recheck
POST /api/egeria/linkage/recheck
GET /api/egeria/linkage/stale
GET /api/egeria/private-zone
GET /api/egeria/resync/scan
GET /api/egeria/resync/scheduler-status
GET /api/egeria/rules/dataclasses
GET /api/egeria/whoami
GET /api/egeria/{slug}/annotations
GET /api/egeria/{slug}/diff
GET /api/egeria/{slug}/egeria-surveys
GET /api/egeria/{slug}/egeria-surveys/{report_guid}/annotations
GET /api/egeria/{slug}/file-type-measurements
GET /api/egeria/{slug}/file-types
POST /api/egeria/{slug}/file-types/commit
POST /api/databases/{slug}/publish
GET /api/catalogue-scope/{slug}/saved-items
POST /api/egeria/{slug}/materialize-annotations
GET /api/egeria/{slug}/publish-state
GET /api/egeria/{slug}/survey-report
POST /api/feedback
POST /api/feedback/answer
GET /api/filesystems/
GET /api/filesystems/by-passages
GET /api/filesystems/reach-mechanisms
GET /api/filesystems/{slug}/class-match
GET /api/filesystems/{slug}/derived
GET /api/filesystems/{slug}/egeria-surveys
GET /api/filesystems/{slug}/egeria-surveys/{report_guid}/annotations
GET /api/filesystems/{slug}/file-profiles
GET /api/filesystems/{slug}/folder-links
GET /api/filesystems/{slug}/folder-links/plan
GET /api/filesystems/{slug}/folder-survey
GET /api/filesystems/{slug}/hash-beyond-limits
GET /api/filesystems/{slug}/layout-compare
GET /api/filesystems/{slug}/layout-drift
GET /api/filesystems/{slug}/layout-profiles
GET /api/filesystems/{slug}/layout-publish
GET /api/filesystems/{slug}/glossary-review
GET /api/filesystems/{slug}/layout-units
GET /api/filesystems/{slug}/narrative-docs
GET /api/filesystems/{slug}/questions
GET /api/filesystems/{slug}/reach
GET /api/filesystems/{slug}/reachability/history
GET /api/filesystems/{slug}/review
GET /api/filesystems/{slug}/root-folder
GET /api/filesystems/{slug}/stored-key
GET /api/filesystems/{slug}/sub-resources
GET /api/filesystems/{slug}/sub-resources/options
GET /api/filesystems/{slug}/survey-results
GET /api/filesystems/{slug}/survey-results/boards
GET /api/filesystems/{slug}/surveys/latest
GET /api/first-index/ask
GET /api/first-index/progress
POST /api/investigations/
GET /api/investigations/classifications
GET /api/investigations/purposes
GET /api/investigations/purposes/free-text
GET /api/logs/
GET /api/native-surveys/database/{slug}/reports/{report_guid}/databases-without-result
GET /api/native-surveys/{entity_type}/{slug}
POST /api/native-surveys/{entity_type}/{slug}/check
POST /api/native-surveys/{entity_type}/{slug}/refresh
GET /api/native-surveys/{entity_type}/{slug}/reports/{report_guid}
GET /api/open-data/adapters
GET /api/open-data/datasets
GET /api/open-data/datasets/{slug}
GET /api/open-data/datasets/{slug}/analyses/{analysis_id}/price
POST /api/open-data/datasets/{slug}/analyses/{analysis_id}/run
POST /api/open-data/datasets/{slug}/license-type
GET /api/open-data/datasets/{slug}/publish
POST /api/open-data/datasets/{slug}/publish
GET /api/open-data/datasets/{slug}/questions
GET /api/open-data/directories
POST /api/open-data/directories
POST /api/open-data/directories/{slug}/import
GET /api/open-data/directories/{slug}/price
POST /api/open-data/directories/{slug}/run
GET /api/open-data/portal-seeds
POST /api/open-data/portal-seeds/add
GET /api/open-data/portals
POST /api/open-data/portals
POST /api/open-data/portals/check
GET /api/open-data/portals/{slug}/price
POST /api/open-data/portals/{slug}/search
GET /api/open-data/repositories/{repo_slug}/dataset
GET /api/open-data/work-lists/{slug}/profile
POST /api/open-data/work-lists/{slug}/profile
POST /api/open-data/work-lists/{slug}/refresh
GET /api/open-data/work-lists/{slug}/refresh-price
GET /api/open-data/work-lists/{slug}/runs
POST /api/open-data/work-lists/{slug}/scout
GET /api/open-data/work-lists/{slug}/scout-price
GET /api/outbox/
GET /api/prefect/flow-runs
GET /api/prefect/status
POST /api/prerequisites/capability-rfa
POST /api/prerequisites/plan
POST /api/project-context/{entity_type}/{slug}
GET /api/projects/
GET /api/projects/entity/{entity_type}/{slug}/records
GET /api/projects/groups
POST /api/projects/groups
GET /api/projects/groups/suggestions
GET /api/projects/{slug}
GET /api/projects/{slug}/analyses-index
GET /api/projects/{slug}/analyses/{analysis_id}/measurements
GET /api/projects/{slug}/analyses/{analysis_id}/results
GET /api/projects/{slug}/analyses/{analysis_id}/trend
GET /api/projects/{slug}/architecture/publish-plan
GET /api/projects/{slug}/catalogue-depth-offer
GET /api/projects/{slug}/components/blueprints
GET /api/projects/{slug}/components/leaves
GET /api/projects/{slug}/components/tree
GET /api/projects/{slug}/curate/commits/latest
POST /api/projects/{slug}/curate/commits/{cid}/layer2-offer
GET /api/projects/{slug}/curate/commits/{curation_id}
GET /api/projects/{slug}/curate/plan
GET /api/projects/{slug}/dependencies
GET /api/projects/{slug}/depth-offer
GET /api/projects/{slug}/environment-blueprint
GET /api/projects/{slug}/gaps
POST /api/projects/{slug}/gaps/{gap_id}/rfa
POST /api/projects/{slug}/group
GET /api/projects/{slug}/members/{analysis_id}
GET /api/projects/{slug}/members/{analysis_id}/children
POST /api/projects/{slug}/members/{analysis_id}/report
GET /api/projects/{slug}/records
GET /api/projects/{slug}/records/{record_id}
GET /api/projects/{slug}/scope-events
POST /api/projects/{slug}/scope-events
GET /api/projects/{slug}/scouting-overview
GET /api/projects/{slug}/scouting-questions
GET /api/projects/{slug}/sub-resources
GET /api/projects/{slug}/sub-resources/analyses/{analysis_id}/results
GET /api/projects/{slug}/survey-results
GET /api/projects/{slug}/survey-results/boards
GET /api/projects/{slug}/survey-results/summary
GET /api/publish-table/{entity_type}/{slug}
POST /api/quality-batch/price
GET /api/quality-checks/{slug}/proposals
GET /api/quality-checks/{slug}/rules
POST /api/query/
POST /api/query/feedback
POST /api/query/stream
GET /api/resource-rights/{entity_type}/{slug}/removal
GET /api/schedules/
GET /api/schedules/{entity_type}/{slug}
GET /api/start
GET /api/start/
GET /api/start/{kind}/{slug}
GET /api/start/{kind}/{slug}/press
GET /api/stats/compare/charts/stats
GET /api/stats/databases/{slug}/column_types
GET /api/stats/databases/{slug}/schema_distribution
GET /api/stats/databases/{slug}/statistics_currency
GET /api/stats/databases/{slug}/survey_history
GET /api/stats/databases/{slug}/table_growth
GET /api/stats/databases/{slug}/table_sizes
GET /api/stats/{slug}
GET /api/stats/{slug}/charts/commits
GET /api/stats/{slug}/charts/file_types
GET /api/stats/{slug}/charts/health
GET /api/stats/{slug}/charts/languages
GET /api/stats/{slug}/charts/stars
GET /api/stats/{slug}/charts/survey_history
GET /api/stats/{slug}/charts/top_committers
GET /api/stats/{slug}/charts/weekly_commits
GET /api/stats/{slug}/history
GET /api/survey-definitions/definitions
GET /api/survey-definitions/{entity_type}/{slug}/candidates
GET /api/table-results/{resource_kind}/{slug}/{analysis_id}
GET /api/v1/change-checks
GET /api/v1/change-checks/
GET /api/v1/change-checks/{check_id}
GET /api/v1/decisions
GET /api/v1/decisions/
POST /api/webhook/github
GET /api/work-lists/column-types
GET /health/hardware
"""

#: The caller's own: their session, the login they hold, the reason they gave, what chat proposed to them.
OWN = """
POST /api/chat-proposals/{proposal_id}/add
POST /api/chat-proposals/{proposal_id}/close
POST /api/databases/{slug}/preview
DELETE /api/databases/{slug}/preview/credential
GET /api/databases/{slug}/preview/credential
PUT /api/databases/{slug}/preview/credential
DELETE /api/databases/{slug}/logins/{login_id}
GET /api/databases/{slug}/logins
POST /api/v1/decisions/{decision_id}/reason
"""

#: Anyone signed in, but only what they may see: what is someone else's private is left out or unknown.
SEE = """
GET /api/activity/
GET /api/activity/rfas
GET /api/activity/rfas/dismissals
POST /api/activity/rfas/dismissals/{dismissal_id}/clear
POST /api/activity/rfas/{rfa_id}/dismiss
GET /api/activity/{entry_id}
GET /api/activity/{entry_id}/declared-vs-received
GET /api/curate/feedback-state/{entity_type}/{slug}
GET /api/curate/feedback/{entity_type}/{slug}
GET /api/curate/notes/{entity_type}/{slug}
GET /api/discovery/import/{batch_id}
GET /api/investigations/
GET /api/investigations/{slug}
GET /api/investigations/{slug}/delete-preview
GET /api/investigations/{slug}/dispositions
GET /api/investigations/{slug}/link-status
GET /api/investigations/{slug}/members
GET /api/investigations/{slug}/next-steps
GET /api/investigations/{slug}/scope.csv
POST /api/journal/investigation/{slug}/turn
GET /api/journal/{entity_type}/{slug}
POST /api/journal/{entity_type}/{slug}
POST /api/open-data/import-from-repository
GET /api/open-data/investigations/{slug}/data-request
PUT /api/open-data/investigations/{slug}/data-request
POST /api/open-data/lens-terms
POST /api/open-data/portals/{slug}/import
POST /api/open-data/work-lists/{slug}/fit
POST /api/projects/entity/{entity_type}/{slug}/records/{record_id}/act
POST /api/projects/{slug}/members/{analysis_id}/promote
POST /api/projects/{slug}/records/{record_id}/act
GET /api/runs/
GET /api/runs/{run_id}
POST /api/v1/change-checks
POST /api/v1/change-checks/
GET /api/work-lists/
POST /api/work-lists/
POST /api/work-lists/runs/batch
GET /api/work-lists/runs/sets/{set_id}
GET /api/work-lists/{slug}
GET /api/work-lists/{slug}/export.csv
PUT /api/work-lists/{slug}/hidden
POST /api/work-lists/{slug}/members
DELETE /api/work-lists/{slug}/members/{entity_slug}
POST /api/work-lists/{slug}/promote
POST /api/work-lists/{slug}/reapply
POST /api/work-lists/{slug}/runs/per-kind
GET /api/work-lists/{slug}/set-steps
"""

#: Needs a right on what it changes: start, publish, curate or remove, being its owner or who asked for it.
RIGHTS = """
PATCH /api/activity/rfas/{rfa_id}
PATCH /api/activity/rfas/{rfa_id}/notes
DELETE /api/admin/repair/repos/{slug}/memberships/{investigation_slug}
DELETE /api/api-reference/{slug}/instance
PUT /api/api-reference/{slug}/instance
POST /api/api-reference/{slug}/instance/refetch
POST /api/catalogue-scope/{slug}/commit
PUT /api/catalogue-scope/{slug}/depth
PUT /api/catalogue-scope/{slug}/node
POST /api/catalogue-scope/{slug}/node/clear
POST /api/catalogue-scope/{slug}/node/confirm
POST /api/catalogue-scope/{slug}/node/override
POST /api/catalogue-scope/{slug}/nodes
POST /api/catalogue-scope/{slug}/reanchor
POST /api/catalogue-scope/{slug}/redeclare
POST /api/curate/blueprint-verdicts/{entity_type}/{slug}
POST /api/curate/egeria-sync/{entity_type}/{slug}
POST /api/curate/tags/{entity_type}/{slug}
DELETE /api/curate/tags/{entity_type}/{slug}/{tag}
DELETE /api/databases/{slug}
POST /api/databases/{slug}/analyses/{analysis_id}/run
POST /api/databases/{slug}/chain
PATCH /api/databases/{slug}/credentials
PATCH /api/databases/{slug}/description
PATCH /api/databases/{slug}/egeria-host
POST /api/databases/{slug}/logins
PUT /api/databases/{slug}/logins/{login_id}/shared
PUT /api/databases/{slug}/glossary-review/verdict
POST /api/databases/{slug}/review/send-data-classes
PUT /api/databases/{slug}/review/verdict
DELETE /api/db-servers/{slug}
PATCH /api/db-servers/{slug}/egeria-host
POST /api/db-servers/{slug}/test
DELETE /api/discovery/sources/{slug}
POST /api/doc-sources/{entity_type}/{slug}
DELETE /api/doc-sources/{entity_type}/{slug}/{source_id}
POST /api/egeria/linkage/{entity_type}/{slug}/resolve
POST /api/egeria/{slug}/forget-links
POST /api/egeria/{slug}/publish-all
POST /api/egeria/{slug}/publish-report
POST /api/egeria/{slug}/resurvey
POST /api/egeria/{slug}/survey
POST /api/filesystems/
POST /api/filesystems/check-mount
POST /api/filesystems/check-reach
PATCH /api/filesystems/{slug}
DELETE /api/filesystems/{slug}/
POST /api/filesystems/{slug}/analyses/{analysis_id}/run
POST /api/filesystems/{slug}/attach-root
POST /api/filesystems/{slug}/class-match
POST /api/filesystems/{slug}/derive
POST /api/filesystems/{slug}/discovery-contents
POST /api/filesystems/{slug}/file-profiles
POST /api/filesystems/{slug}/file-profiles/publish
POST /api/filesystems/{slug}/file-profiles/read-egeria
POST /api/filesystems/{slug}/findings/request-action
POST /api/filesystems/{slug}/folder-links
POST /api/filesystems/{slug}/folder-survey
POST /api/filesystems/{slug}/folder-survey/publish
PUT /api/filesystems/{slug}/glossary-review/verdict
POST /api/filesystems/{slug}/glossary-terms
POST /api/filesystems/{slug}/hash-beyond-limits
POST /api/filesystems/{slug}/hash-beyond-limits/cancel
POST /api/filesystems/{slug}/layout-compare
PUT /api/filesystems/{slug}/layout-profiles
POST /api/filesystems/{slug}/layout-publish
POST /api/filesystems/{slug}/layout-withdraw
POST /api/filesystems/{slug}/mount-source/accept
POST /api/filesystems/{slug}/narrative-docs
POST /api/filesystems/{slug}/reach
POST /api/filesystems/{slug}/review/publish-data-classes
PUT /api/filesystems/{slug}/review/verdict
POST /api/filesystems/{slug}/stage-survey
PUT /api/filesystems/{slug}/stored-key
POST /api/filesystems/{slug}/sub-resources
POST /api/filesystems/{slug}/walk-extensions
POST /api/filesystems/{slug}/walk-extensions/publish
POST /api/filesystems/{slug}/walk-extensions/publish-fingerprints
POST /api/filesystems/{slug}/with-prerequisites
POST /api/first-index/queue
POST /api/first-index/withdraw/{run_id}
DELETE /api/investigations/{slug}
PATCH /api/investigations/{slug}
POST /api/investigations/{slug}/close
POST /api/investigations/{slug}/dispositions/{entity_type}/{entity_slug}
PUT /api/investigations/{slug}/egeria-project
POST /api/investigations/{slug}/journal/publish
POST /api/investigations/{slug}/members
DELETE /api/investigations/{slug}/members/{entity_type}/{entity_slug}
PUT /api/investigations/{slug}/owner
POST /api/investigations/{slug}/promote
POST /api/investigations/{slug}/reclassify
POST /api/investigations/{slug}/relink-members
POST /api/investigations/{slug}/reopen
POST /api/investigations/{slug}/suspend
POST /api/investigations/{slug}/sync-egeria
POST /api/native-surveys/{entity_type}/{slug}/egeria-actions/{engine_action_guid}/cancel
POST /api/native-surveys/{entity_type}/{slug}/process-runs/{instance_guid}/cancel
POST /api/native-surveys/{entity_type}/{slug}/register
POST /api/native-surveys/{entity_type}/{slug}/run
DELETE /api/open-data/portals/{slug}
POST /api/prefect/flow-runs/{flow_run_id}/cancel
POST /api/prerequisites/run
DELETE /api/projects/groups/{slug}
DELETE /api/projects/{slug}
POST /api/projects/{slug}/analyses/{analysis_id}/run
POST /api/projects/{slug}/architecture/publish
POST /api/projects/{slug}/components/reclassify
POST /api/projects/{slug}/components/verdicts
POST /api/projects/{slug}/curate/commit
POST /api/projects/{slug}/dependencies/confirm
POST /api/projects/{slug}/read-code-again
POST /api/projects/{slug}/refresh
POST /api/projects/{slug}/scouting-scan
DELETE /api/projects/{slug}/sub-resources
POST /api/projects/{slug}/sub-resources/analyses/{analysis_id}/run
POST /api/projects/{slug}/sub-resources/catalog
PUT /api/publish-table/{entity_type}/{slug}/choice
POST /api/quality-batch/run
POST /api/quality-checks/{slug}/publish-rules
POST /api/quality-checks/{slug}/table-comparison
POST /api/quality-checks/{slug}/verdict
POST /api/runs/{run_id}/cancel
POST /api/schedules/{entity_type}/{slug}
DELETE /api/schedules/{entity_type}/{slug}/{analysis_id}
POST /api/schedules/{entity_type}/{slug}/{analysis_id}/run
POST /api/start/{kind}/{slug}/waits/{wait_id}/withdraw
POST /api/survey-definitions/{entity_type}/{slug}/run
DELETE /api/work-lists/{slug}
POST /api/work-lists/{slug}/add-to-investigation
PUT /api/work-lists/{slug}/investigation
POST /api/work-lists/{slug}/publish
POST /api/work-lists/{slug}/set-steps/{step}/run
"""

#: An admin.
ADMIN = """
POST /api/admin/repair/database-server-links
POST /api/admin/repair/repos/{slug}/collections/enable
POST /api/admin/repair/repos/{slug}/github-url
POST /api/admin/repair/repos/{slug}/memberships/repoint
POST /api/admin/repair/repos/{slug}/rename
GET /api/analyses/step-packages
GET /api/api-reference/policy
POST /api/bootstrap/dr-egeria/run
POST /api/bootstrap/run
GET /api/curate/feedback
GET /api/egeria/admin-status
POST /api/egeria/linkage/resolve-all
GET /api/egeria/mounts
POST /api/egeria/resync/apply
GET /api/feedback
GET /api/feedback/causes
GET /api/feedback/look-counts
DELETE /api/feedback/resource_feedback/{row_id}
GET /api/feedback/resource_feedback/{row_id}
PATCH /api/feedback/resource_feedback/{row_id}
GET /api/feedback/stats
GET /api/feedback/{feedback_id}
PATCH /api/feedback/{feedback_id}
GET /api/feedback/{feedback_id}/diagnosis
POST /api/feedback/{feedback_id}/routes/{cause}/reroute
POST /api/outbox/purge
POST /api/outbox/{row_id}/retry
GET /api/quality-checks/settings
GET /api/reindex/ask
GET /api/reindex/progress
POST /api/reindex/queue
POST /api/reindex/{run_id}/accept
POST /api/reindex/{run_id}/cancel
POST /api/reindex/{slug}/discard-previous
POST /api/reindex/{slug}/undo
"""


LISTS = {"PUBLIC": PUBLIC, "SIGNED_IN": SIGNED_IN, "OWN": OWN, "SEE": SEE, "RIGHTS": RIGHTS, "ADMIN": ADMIN}
WHO = {route: name for name, routes in LISTS.items() for route in routes.split("\n") if route}

ADMIN_CHECK = r"require_admin|is_admin_request|_require_admin|admin_auth|is_admin"
RIGHTS_CHECK = (r"require_resource_write|authorize_resource_write|resource_access|writes_access|start_refusal|_refusals?\(|"
                r"refusal|access_words|_authorize|authorize_|require_removal|rights|_require_change|_require_cancel|"
                r"_require_schedule_rights|is_curator|_permitted|CurationDenied|NotYours|"
                r"hash_override\.(start|cancel)\(")
SEE_CHECK = (r"Viewer|_viewer|_entry\(|visible_|_visible|viewer_user_id|get_investigation|list_investigations|WorkLists|"
             r"_guard|_investigation_read|_check_investigation")


def _routes():
    """("METHOD path", endpoint, dependencies) of every route with a handler of RE's own."""
    from fastapi.routing import APIRoute

    from resource_explorer.web.app import app

    for item in app.routes:
        found = [item] if isinstance(item, APIRoute) else item.effective_route_contexts() if hasattr(
            item, "effective_route_contexts") else []           # an included router (FastAPI keeps it whole)
        for c in found:
            for method in sorted(c.methods - {"HEAD"}):
                yield f"{method} {c.path}", c.endpoint, c.dependencies


def _source(endpoint, dependencies) -> str:
    """The handler, what it depends on, and its own module's helpers that it calls."""
    out = []
    for fn in [inspect.unwrap(endpoint), *(d.dependency for d in dependencies or [])]:
        src = inspect.getsource(fn)
        module = sys.modules[fn.__module__]
        out.append(src)
        for name in sorted(set(re.findall(r"\b(\w+)\(", src))):
            helper = getattr(module, name, None)
            if inspect.isfunction(helper) and helper.__module__ == fn.__module__ and helper is not fn:
                out.append(inspect.getsource(helper))
    return "\n".join(out)


def test_every_route_is_listed_once_with_who_may_use_it():
    routes = {route for route, _endpoint, _deps in _routes()}
    assert len(routes) > 450, "the scan found fewer routes than the app has: is it reading the included routers?"
    assert not routes - set(WHO), "say who may use these, in the list they belong in: " + ", ".join(sorted(routes - set(WHO)))
    assert not set(WHO) - routes, "listed, but not a route any more: " + ", ".join(sorted(set(WHO) - routes))
    assert sum(len(r.split()) // 2 for r in LISTS.values()) == len(WHO), "a route is in two lists"


def test_the_public_routes_are_the_sign_in_policys():
    from resource_explorer.auth import get_policy

    policy = get_policy()
    open_to_all = {route for route in WHO if policy.is_public(route.split()[1])}
    assert open_to_all == {route for route, who in WHO.items() if who == "PUBLIC"}


def test_a_route_that_is_said_to_check_does():
    asks = {"ADMIN": ADMIN_CHECK, "RIGHTS": f"{RIGHTS_CHECK}|{ADMIN_CHECK}", "SEE": SEE_CHECK}
    silent = [f"{route} ({WHO[route]})" for route, endpoint, deps in _routes()
              if WHO.get(route) in asks and not re.search(asks[WHO[route]], _source(endpoint, deps))]
    assert not silent, f"no check found in: {silent}"

