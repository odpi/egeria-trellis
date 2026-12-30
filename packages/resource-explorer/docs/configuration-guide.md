# Resource Explorer — Configuration Guide

**Status:** live. Operator guide; the best-maintained user-facing document.

**Last revised:** 2026-12-04

This guide covers installation, configuration, Egeria integration, scheduled analyses, and troubleshooting. Every
setting is listed in [Settings reference](#settings-reference); health checks and logs are in
[Health and logs](#health-and-logs). For using Resource Explorer, see the [user guide](user-guide.md).

This guide was called the Admin Guide; `admin-guide.md` now points here.

---

## Requirements

| Component | Minimum | Notes |
|-----------|---------|-------|
| Python | 3.12 | 3.13 supported |
| uv | any recent | package manager |
| PostgreSQL/pgvector | pg17 | RE's own vector store + registry — required for RAG; shared with Egeria Advisor's `egeria_advisor` database in a Trellis checkout, or a standalone instance for a from-scratch environment |
| SQLite | 3.35+ | ships with Python; optional fallback for the registry only, via `REGISTRY_DATABASE_URL` |
| Ollama | any | default LLM backend; can use OpenAI/Anthropic instead |
| Egeria | 6.4 | required (if you are on Egeria 6.3, upgrade Egeria first): surveys and the catalog use it, and signing in needs it because Egeria is the identity provider |
| PostgreSQL (target databases) | 12+ | only needed for surveying *external* databases via the database surveyor — unrelated to RE's own storage backend above |
| `ast-grep-cli` | ≥0.45.1 | **not** a system prerequisite — a `uv sync` dependency, same as any Python package. It's wheel-distributed with prebuilt binaries for macOS arm64/x86_64, manylinux aarch64/x86_64, and Windows, so `uv sync` provisions the binary and `uv.lock` pins its version; there's nothing to `brew install`. Backs Architecture Recovery's code-marker detection (see below). |

---

## Installation

```bash
git clone https://github.com/odpi/egeria-trellis.git
cd egeria-trellis
uv sync   # from the workspace root: every package, into one shared .venv

cp packages/resource-explorer/.env.example packages/resource-explorer/.env
# Edit .env — see Configuration section below
```

---

## Configuration

All settings are in `.env` (loaded via `resource_explorer/config.py` using Pydantic Settings).

### Required

```bash
GITHUB_TOKEN=ghp_...          # GitHub personal access token (read scope is enough). SET IT: without one GitHub allows 60 requests an hour and a survey's commit history comes back empty or partial; RE warns at startup
```

### LLM backend (default: Ollama)

The model settings are nested: two underscores separate the levels (`LLM__OLLAMA__MODEL` is the Ollama model).

```bash
LLM__BACKEND=ollama            # ollama | openai | anthropic
LLM__OLLAMA__BASE_URL=http://localhost:11434
LLM__OLLAMA__MODEL=llama3.1:8b # overrides the model the tier picks

# If using OpenAI:
LLM__BACKEND=openai
LLM__OPENAI__MODEL=gpt-4o-mini
OPENAI_API_KEY=                # read by the OpenAI client library, not by RE; set a value of your own

# If using Anthropic:
LLM__BACKEND=anthropic
LLM__ANTHROPIC__MODEL=claude-haiku-4-5-20251001
ANTHROPIC_API_KEY=             # read by the Anthropic client library, not by RE; set a value of your own
```

The single-underscore names (`LLM_BACKEND`, `OLLAMA_MODEL`, `OPENAI_MODEL`, `ANTHROPIC_MODEL`) are not read.

### Model tier and compile limits

`EXPLORER_MODEL_TIER` picks a machine profile: `dev` (the default), `demo-gpu` or `demo-cpu`. A tier sets the
Ollama model, `num_ctx`, the RAG token budget and the two compile limits below. `LLM__OLLAMA__MODEL` overrides the
tier's model. The resolved values are logged at start-up on the `LLM tier resolved:` line.

The chat compiles stored analysis results into the prompt as evidence. Two limits shape that compile:

| Setting (tier preset) | Env override | Default, every tier | Meaning |
|---|---|---|---|
| `compile_evidence_budget_chars` | `EXPLORER_COMPILE_EVIDENCE_BUDGET_CHARS` | 6000 | Characters of evidence in the prompt. Whole integer, 1 or more. |
| `compile_max_sections` | `EXPLORER_COMPILE_MAX_SECTIONS` | 12 | Ranked evidence sections that compete for the budget. 0 means no cap. |

Precedence is the same as for the model: the env var if set, then the tier's preset. An unusable value (not an
integer, or below the minimum) is logged and ignored, so a typo falls back to the tier's value rather than stopping
the server. Both values are in each compile's identity (`compile_id`), and the compile panel shows the budget and
the cap beside the other manifest rows. The multi-resource compile (compare, integration) uses the same budget and
measures its matrix and preamble as assembled; it holds no reserved share, so there is no setting for one.

**Why 12 sections.** Measured 2026-09-09 on the three experiment repos, 6 questions each, at budget 6000:
uncapped, about 26 sections share the budget and only 22% reach FULL detail (the rest sit at SUMMARY, which the
model then narrates as if it were the answer). With the cap at 12, 88% of sections reach FULL and 52 of 54
top-ranked sections are at FULL, with the budget (median 5,610 characters used), not the cap, deciding the last
sections in. A cap of 8 gives 90% FULL but leaves the budget under-used (median 4,368). The comment above
`MAX_EVIDENCE_SECTIONS` in `context_compile.py` has the full table.

**Keep the budget consistent with `num_ctx`.** The budget is characters, `num_ctx` is tokens. 6,000 characters of
evidence is roughly 1,500 to 2,000 tokens, which fits comfortably in the 8,192-token window the demo tiers use, with
room for the instructions, the question, tool results and the answer (`llm.ollama.max_tokens`, 4096). If you lower
`num_ctx` below 8,192, lower `compile_evidence_budget_chars` with it; a prompt that overflows the window is
truncated by Ollama without warning. Raising the budget on `dev` (32,768 tokens) is safe well past 6,000, but
re-measure the cap if you do, since the cap was chosen at 6000.

### The web UI

`/` and `/next` serve the one UI. (The Classic UI and `RE_DEFAULT_UI` were removed 2026-10-21.)

```bash
# Optional. The URL a browser on another machine uses to reach this RE (the same value as the
# Portal's EGERIA_RESOURCE_EXPLORER_URL). A published work list's WorkingSet carries
# additionalProperties.resourceExplorerUrl = <this>/next?worklist=<slug>, so the Portal can link back.
# Unset: no link is written (there is no localhost default).
RE_PUBLIC_URL=http://<box-hostname>:8810
```

### Prefect (optional): running steps on a worker

RE can hand chosen survey steps to a Prefect worker instead of running them in its own process. Prefect is on by
default: with no Prefect server, RE says so at startup and runs everything in-process. Set `PREFECT_ENABLED=false`
only if you will never use Prefect (the QuickStart demo compose does). The settings are `PREFECT_API_URL`,
`PREFECT_WORK_POOL` (default `resource-explorer-pool`, the pool the bundled workers serve) and
`PREFECT_DISPATCH_STEPS`.

`PREFECT_DISPATCH_STEPS` (empty by default, so nothing is dispatched) and where each step's placement is recorded
are described in [deploying-trellis-with-quickstart.md §5.1](../../../docs/deploying-trellis-with-quickstart.md#51-prefect-step-dispatch-resource-explorer).
**After a code change, restart the worker first, then RE**, so RE's startup check finds a worker on its own commit.

### pgvector / registry

```bash
# Defaults already point at the shared egeria_advisor Postgres instance
# (localhost:5442, database egeria_advisor, schema resource_explorer), but
# PGVECTOR_PASSWORD must be set: there is no built-in password, and RE
# refuses to start naming it. Override the rest for a from-scratch environment:
PGVECTOR_HOST=localhost
PGVECTOR_PORT=5442
PGVECTOR_DBNAME=egeria_advisor
PGVECTOR_USER=egeria_advisor
PGVECTOR_PASSWORD=<the shared Postgres password>   # REQUIRED: no built-in default

# Registry defaults to the same Postgres instance/database, own schema. To
# fall back to local SQLite instead:
REGISTRY_DATABASE_URL=sqlite:///data/registry.db
```

### Egeria

```bash
EGERIA_PLATFORM_URL=https://localhost:9443
EGERIA_VIEW_SERVER=qs-view-server
EGERIA_ENGINE_HOST=engine-host
# RE's daemon identity: RE's own Egeria account (see "RE's daemon account" below).
# Development bootstrap; not for a shipped product.
RE_DAEMON_USER_ID=resourceexplorernpa
RE_DAEMON_USER_PASSWORD=…
# Optional login-form prefill; never the daemon's userId (which is never offered or accepted)
RE_LOGIN_DEFAULT_USER=
# Further Egeria platforms RE may send a credential to (comma separated); the platform above is
# always allowed, any other URL a resource names is refused before a request is made
EGERIA_ALLOWED_PLATFORM_URLS=
EGERIA_KAFKA_ENDPOINT=localhost:9092

# Default governance zones assigned to new assets when cataloging (JSON list)
EGERIA__DEFAULT_CATALOG_ZONES=["data-lake","analytics"]

# Default governance zones for survey-triggered asset creation
EGERIA__DEFAULT_SURVEY_ZONES=["survey-zone"]
```

Zone names can also be specified per-operation via the Egeria publish panel in the web UI (comma-separated text field), or via the `zone_names` field in the `POST /api/egeria/{slug}/publish` body.

**Egeria is a hard dependency as of 2026-09-04**, because it is also the identity provider — see
"Authentication" below. Beyond signing in, it is required for:
- `resource-explorer survey --publish` (writes to Egeria catalog)
- Egeria-native database survey
- RFA lifecycle management
- Reading Egeria annotation results back into the survey report

### Who RE calls Egeria as

**Decision (project owner, 2026-10-09):** a person's direct actions run as that person; queued and
background work runs as RE's daemon identity, with the requester recorded.

- **Inside a browser request** (bulk operations, link repairs, reads, publishes, inline outbox
  drains): the signed-in person, on their Egeria bearer token. With no sign-in, or an expired one,
  the call is refused (401), never retried as anyone else. An Egeria security refusal is shown as
  "refused by Egeria" with Egeria's own sentence.
- **Queued work** (surveys, analyses, a queued Publish, Curate commit or catalog commit): RE's
  daemon identity (see "RE's daemon account" below), with the person recorded as the run's `requested_by`, in the
  element's `additionalProperties.requestedBy`, and in its Ownership classification (the owner
  declared on the resource's Context when there is one, otherwise the requester). A queued
  person-action with no requester recorded fails rather than writing anonymously.
- **A run a person starts publishes as that person.** When a queued survey run was started by a signed-in person,
  RE keeps their Egeria session in memory until the run ends (at most `RE_PRESSER_HOLD_TTL_SECONDS`, default two
  hours) and publishes the results with it. The measuring and reading still run as the daemon. If the session has
  lapsed when the run publishes, the run writes nothing and its card says to press Publish.
- **A scheduled run acts for the person who set the schedule.** Saving an enabled schedule records the signed-in
  person; each timer run then reaches Egeria as the daemon with that person as the requester, and checks their
  rights again. Setting a schedule on a resource needs the right to publish it, because a run on a resource linked to
  an Egeria project publishes what it measures.
- **A schedule with no recorded owner** (saved before schedules recorded who set them) has no one to act for. Its
  runs write to Egeria only while no zone is in use. Save the schedule again, enabled, to record yourself as its
  owner.
- **Background loops** (scheduler, the outbox drain loop, bootstrap, resync, reachability): RE's
  daemon identity. The **outbox drain loop runs as the daemon**.
- **Per-resource Egeria credentials are no longer used.** The Egeria user/password once typed into
  the database-server, database and file-system registration dialogs are neither accepted, stored
  nor read; a request that still sends them has them ignored, with a log warning that names the
  fields (never the values). A resource's Egeria URL and view server still choose *which* Egeria,
  under the allowed-platforms rule above. Values stored before 2026-10-09 remain in the registry's
  columns until the owner decides how to clear them.

### RE's daemon account

Background and queued work runs as RE's own Egeria account, `resourceexplorernpa`: a DIGITAL
account in Egeria's platform user directory, in its `governanceEngine` and `omagServer` lists
(ITProfile `ITProfile::ResourceExplorer`). Egeria's administrator creates and maintains the
account; RE holds only the credential it presents.

- **Today: `.env`.** `RE_DAEMON_USER_ID` / `RE_DAEMON_USER_PASSWORD` (the old `EGERIA_USER_ID` / `EGERIA_USER_PASSWORD` are still read in 6.4, with a warning at startup; use the new names). **Development bootstrap; not for a
  shipped product.** RE logs one INFO line at startup naming the source, e.g. `daemon identity:
  'resourceexplorernpa' from .env (RE_DAEMON_USER_ID) — development bootstrap; not for a shipped
  product` (never a password).
- **The product source is an open decision**, pending a discussion with the Egeria lead. The
  options: an RE-side secret store or file, or an Egeria API path (being researched). Whatever is
  chosen replaces one function, `egeria_clients._daemon_credential()`, and nothing else.
- **The password in `.env` and the account's password in Egeria's user directory must be the
  same.** Egeria 6.2 caches users: editing an EXISTING user (its password or its lists) takes
  effect only after a platform restart (pyegeria ISSUE-130).
- **The daemon is a service account, not a person.** An interactive sign-in as its userId (the
  login form, a Portal token, or a raw Egeria bearer on the agent endpoint) is refused with "this
  is Resource Explorer's own service account; sign in as yourself", and the public login-form
  defaults (`GET /api/auth/defaults`) never offer it: they return `RE_LOGIN_DEFAULT_USER` when
  set, else nothing. Anyone who used to sign in with the old shared persona in `EGERIA_USER_ID` (now `RE_DAEMON_USER_ID`)
  now signs in as themselves.
- **Where to see it.** The connection popover's "Background work as" row and `GET
  /api/egeria/whoami` (`daemon: {user_id, source}`).

### RE in Egeria's actor graph

- **At startup** (the worker's one-shot bootstrap, as the daemon) RE ensures the ITProfile
  `ITProfile::ResourceExplorer`, a UserIdentity `UserIdentity::<RE_DAEMON_USER_ID>` and their
  ProfileIdentity link. It adopts existing ones by qualifiedName, creates only when Egeria says
  they are absent, and refuses (creating nothing) on duplicates, on a UserIdentity for the same
  userId under another qualifiedName, or on a link to another profile. A changed daemon userId
  gets its own UserIdentity on the same ITProfile; the old link stays (RE has no delete path).
  The outcome is one log line and the popover's "RE identity in Egeria" row: `present`,
  `created (...)` or `could not check (reason)`. Startup never waits on it.
- **Ownership for a person** names their profile (owner = the profile's qualifiedName,
  ownerTypeName = its type, ownerPropertyName `qualifiedName`, as Egeria's own OpenLineage
  cataloguer writes it) when their UserIdentity is linked to one, else their userId
  (`UserIdentity`/`userId`). The lookup is read-only, cached (5 minutes; a failure 1 minute),
  memoized per press and bounded (15 s); a failure falls back to the userId form and shows in the
  popover. RE never creates an identity for a person.
- **The owner's login is recorded with the owner**, in `Ownership.userIds`; what is shown as the owner doesn't change.
  For a person it is their own login. For an owner typed on Context, it is that login when Egeria has a user identity or
  an account with exactly that name, and otherwise, as for a team, the login of the person who publishes. If no login is
  known at all, no owner is written, and the result says so.
- **An owner already recorded in Egeria is kept.** RE writes an owner only on an element that has none. If the owner
  can't be read, none is written. The publish result says which of these happened. The one exception is a database: a
  signed owner on its Context tab replaces an owner that RE recorded writing there, if it and its login are unchanged in
  Egeria. To change any other recorded owner, change it in Egeria.
- **Owners that RE wrote before it recorded logins** get their login the next time the resource is published, or all at
  once with `resource-explorer repair owner-logins` (see "Upgrading").
- **Known limits.** Two RE deployments with separate registries pointed at one Egeria could both
  create on a first run (Egeria has no upsert by qualifiedName; the next start refuses the
  duplicate and reports it). An ITProfile or UserIdentity in a zone the daemon cannot read comes
  back as no element, so it reads as absent. Both are open questions for the Egeria lead.

### Authentication

Login is required on every non-public path (`docs/runtime-architecture-plan.md` §4). Users sign in
with an **Egeria user id and password**; RE exchanges the password for an Egeria bearer token once
and issues its own session JWT carrying that token. No password is ever stored or signed into a
token.

Set these in `.env` (like every other RE setting) or as real exported process env vars — a real
env var still wins over `.env` either way. `RE_JWT_SECRET`/`RE_PORTAL_SECRET` each have a
`TRELLIS_*`-named alternative (`TRELLIS_JWT_SECRET`/`TRELLIS_PORTAL_SECRET`) for a compose overlay
that feeds in the app-agnostic name instead; the `RE_*` name wins if both are set.

```bash
# Set it when RE runs as more than one container or beside other Trellis apps: one sign-in
# then works in all of them. With neither RE_JWT_SECRET nor TRELLIS_JWT_SECRET set, RE makes a
# key and keeps it in TRELLIS_KEY_DIR (default ~/.config/trellis), in a file only its own user
# can read. If it cannot, it does not start and says what to set.
RE_JWT_SECRET=<a long random string>

# Only if this deployment accepts Portal SSO. Must match the Portal's own shared secret.
RE_PORTAL_SECRET=<shared with the Egeria Portal>

# Optional. Default 8; the effective session length is whichever is shorter, and Egeria's
# own bearer tokens last one hour.
RE_JWT_TTL_HOURS=8
```

Policy knobs, read as `TRELLIS_<NAME>` first then `EXPLORER_<NAME>` (the app-specific one wins):

| Variable | Default | Effect |
|---|---|---|
| `EXPLORER_REQUIRE_LOGIN` | `true` | `false` turns the gate off entirely. **Not a supported deployment mode** — it exists so a test or a one-off experiment can opt out explicitly rather than by deleting the middleware |
| `EXPLORER_ANONYMOUS_READ` | `false` | Dev-box override: unauthenticated `GET`/`HEAD` is allowed, **writes still 401**. That asymmetry is the point — an anonymous reader cannot create anything, so nothing lands in Egeria without an identity behind it |
| `EXPLORER_PUBLIC_PATHS` | — | Comma-separated, **added** to the defaults, never replacing them (an operator adding an A2A path must not silently drop the login route) |
| `EXPLORER_EXPOSE_OPENAPI` | `false` | Adds `/docs` and `/openapi.json` to the allowlist |

**Sessions last as long as Egeria's token** — one hour by Egeria's default, and every token dies
when the platform restarts (the quickstart leaves `rsa.key-id` empty, so the signing key is random
per restart). Browsers re-log-in; the CLI caches a session (`resource-explorer login`) and says
`session expired at HH:MM` when it lapses.

### Admin gating (who may do admin actions)

A person's role in RE comes from two security groups in Egeria, `ResourceExplorerAdmins` and `ResourceExplorerCurators`;
everyone else is a user. A role sent by the Portal is not used.

**What the two roles allow.** Both allow the same, so choose the members of either group with care:

- work on or remove any resource
- change or delete any investigation the person can see
- publish any resource that is not in a private investigation; those are published only by the investigation's owner

A user can work on resources where Egeria's zones allow it (see "Who may curate and publish" below), and change or delete the
investigations they own.

**When a change takes effect.** The role is read at sign-in. Someone removed from a group keeps the role until their session
ends. If Egeria can't be reached at sign-in, the last answer is used when it is less than seven days old
(`RE_ROLE_CACHE_DAYS`).

**Admin page actions are set separately**, in `.env` (`FeedbackConfig` in `config.py`). Membership of
`ResourceExplorerAdmins` doesn't open them:

```bash
# Either or both. Unset = no admin configured.
FEEDBACK_ADMIN_TOKEN=<a long random string>   # a shared secret, sent by the browser as the X-Admin-Token header
FEEDBACK_ADMIN_USERS=alice,bob                # signed-in user ids (the session JWT's `sub`) that are admins; also accepts a JSON list ["alice","bob"], a single name, or empty (no admins)
# Local dev only: with no admin configured, let any signed-in user do the require_admin actions below.
# RE_ADMIN_OPEN_WHEN_UNCONFIGURED=true
```

An admin is a signed-in request whose session `sub` is listed in `FEEDBACK_ADMIN_USERS`, or one that presents a
matching `X-Admin-Token`. The browser sends `X-Admin-Token` from the token you enter once in **Admin → Feedback**
(held in `sessionStorage` under `re_admin_token`, for that tab only, and shared with the Classic UI and
`/admin/feedback`). A client-sent `X-Admin-User` header is ignored: until 2026-10-14 it was trusted as sent, so any
signed-in user who knew an admin's name could claim to be them.

**Decision (project owner, 2026-10-14):** with no admin configured, admin actions fail closed; the open behaviour
of 2026-10-09 survives only behind `RE_ADMIN_OPEN_WHEN_UNCONFIGURED=true`, for local dev.

| Gate | What it protects | When no admin is configured |
|---|---|---|
| `is_admin_request` | Curate's feedback listing, Admin → Feedback. It also lets an admin delete another person's work list, cancel another person's Egeria survey, and see where the layout folder is | **Denies everyone** (the dev flag does not apply) |
| `require_admin` | Publish Queue **Retry** and clearing its finished rows; **Run bootstrap now**; **bulk** Egeria Links resolve; applying Egeria resync repairs; repairing a repository's registration or a database's server link; re-indexing; removing a schedule whose resource is gone; reading the Egeria mounts, analytic steps, quality-check settings and API address policy | **Denies everyone** ("no admin configured"), unless `RE_ADMIN_OPEN_WHEN_UNCONFIGURED=true`, which lets any signed-in user act |

An anonymous caller is always refused by `require_admin`. Once an admin is configured the dev flag is ignored. The
Next controls read `GET /api/egeria/admin-status` (`{admin, configured, open}`) and show **admin only** on a control
whenever the server would refuse the caller: not an admin, and either an admin is configured or the deployment is
not `open`.
Resolving a single resource's stale Egeria link (the banner on a repo) is open to any signed-in user either way, and
**Delete in Egeria** is not an RE admin action at all: it keeps only the archive-cascade block (ISSUE-117) on archive/delete.

The block is lifted for ONE database at a time, by `RE_ISSUE_117_BLOCK_OFF=<who>/<UTC ISO time>/<database slug>` (the variable keeps its ISSUE-117 name for compatibility), for 60 minutes after the time stamp. Example: `RE_ISSUE_117_BLOCK_OFF=<your user id>/2026-10-21T14:05:00Z/<database slug>`. Any other shape (a bare clearance, no slug, a bad or future time, an expired stamp) leaves it ON and logs the reason; every other database stays blocked, and an investigation archive (which names no database) stays blocked. The start-up line reads `archive-cascade block: ON` or `archive-cascade block: OFF for <slug> until <UTC>`.

Deletes, for the record:

| Action | RE's rule |
|---|---|
| **Delete locally** (Classic's bulk delete, `/linkage/delete-local`) | Signed-in users only. RE records no creator on a resource, so it cannot yet say "only the creator"; a creator rule needs a column (DDL) and is a later change. |
| **Delete in Egeria** (`/linkage/delete-in-egeria`) | No RE gate: Egeria decides, and the archive-cascade block still refuses every archive/delete while it is ON (per database slug). RE calls Egeria as the **signed-in person**, so Egeria's decision is theirs; a refusal is shown as "refused by Egeria" and never retried as the service account. |

### Governance zones

RE stamps **no zone by default** (owner ruling 2026-10-08: draft is a content status, not a zone). A draft zone exists only if you configure one, and then it is promoted out of on curate-accept:

```bash
# OPTIONAL, no default. When set, unreviewed publishes land in this zone and the worker creates
# it at startup if absent. When unset, RE sends no ZoneMembership at all.
# EXPLORER_DRAFT_ZONE=resource-explorer-draft

# Where curate-accept promotes an element. NO default (configured-only, 2026-10-07): when unset,
# accept clears RE's draft zone and writes no zone ("zones left to Egeria"). Set it only on purpose.
# EXPLORER_PUBLISH_ZONES=<zone>[,<zone>]
# A Curate catalogue commit for a database writes this zone only when it is set, and as its last
# write. Unverified for a second commit (it may lock the service identity, the survey engine and
# the cataloguer out of the element): first use on a throwaway database, with TWO commits.
```

### Who may curate and publish (zones decide)

**Decision (project owner, 2026-10-10):** "rely on Egeria's security model and emulate it - so if zones are used
they can control access - if zones aren't being used then it is open". One check
(`workflows/curate.curation_access`) answers every verdict route (Next branch and blueprint, Classic component and
blueprint, dependency confirmations, node reclassify), every Publish item, the CLI's `curate materialize` and A2A:

1. **Not signed in:** refused.
2. **Resource Explorer curator or admin**, from the person's security groups in Egeria (see "Admin gating" above):
   allowed. It skips the zone check.
3. **Zones not in use:** allowed for any signed-in user. "Not in use" means the element, when it is in Egeria,
   carries no `ZoneMembership`, and RE configures no draft, publish or private zone for it
   (`EXPLORER_DRAFT_ZONE`, `EXPLORER_PUBLISH_ZONES` / `egeria.default_catalog_zones`, a creator-only investigation).
   With nothing configured and the element not yet in Egeria, RE reads nothing from Egeria to decide.
4. **Zones in use:** RE asks what Egeria's own access connector would answer
   (`OpenMetadataAccessSecurityConnector.validateZoneAccess`; mirrored in `zone_access.py`, with file and line
   cited) for **every operation the action performs**: a verdict or a scope decision needs `UPDATE_PROPERTIES`;
   a Publish item needs `CREATE` (new) or `UPDATE_PROPERTIES` (existing), `CLASSIFY` (Ownership and requestedBy)
   and `PUBLISH` (the zone change of promotion), and a blueprint also `ATTACH` on itself and on each member
   component and child blueprint. Putting a resource in a collection needs `ATTACH` on the collection and
   `ATTACH_TO` on the resource. Every change to an element that is already in Egeria needs `READ` as well. RE reads the element's zones (or, for an element not in Egeria yet, the zones
   RE will give it), the caller's user account first (an unknown or disabled account is refused, as Egeria
   does), and each zone's security access control. A zone named after the caller grants (their personal zone);
   **every other zone is secured**: a zone with no control, or whose control has neither a list for the operation
   nor a `DEFAULT` list, grants no one, and any other zone grants only through its list (`allUsers`, the
   account-type group, the account's groups or roles, `instanceOwner`, maintainer groups). `ATTACH_TO` uses the
   `READ` list when it has none of its own. `instanceOwner` follows Egeria 6.4: an element with no owner recorded has
   no owner, one whose owner names no login counts everyone as its owner, and otherwise it is the logins named. One
   granting zone is enough. This is Egeria's rule since e9fd817f4c (in b49c5ed0, the quickstart image 242abf68 and later). A
   refusal never names a zone with no control unless it is one of RE's own configured zones, since such a zone
   is normally someone's personal zone and its name says whose element it is. Reads run as RE's daemon account
   (reason `access_check`), which needs the same platform-operator rights the private-zone setup already needs.

   **`RE_ZONE_RULE`.** Leave it unset for the quickstart (b49c5ed0 or later). Set `RE_ZONE_RULE=legacy` only
   against an Egeria platform built before e9fd817f4c, whose connector ignored a zone with no control (so an
   element whose zones all lacked one was open). RE cannot tell which rule a platform runs; any value other than
   `legacy` is the current rule, which refuses where the old one opened.

   **`RE_ANNOTATION_ANCHOR_RULE`** (interim, 2026-12-06). From odpi/egeria #9499 (38ae6032), Egeria anchors a
   survey report's findings to the resource the report describes, not to the report, and reuses a matching
   finding. A finding then takes the resource's zones, so a creator-only investigation's findings would not stay
   creator-only. Until that is settled, RE does not publish them to such a platform: the publish and the publish
   queue record them as waiting, for the owner too, and write nothing. Public resources publish as before. Leave
   the setting unset for a platform with #9499. Set `RE_ANNOTATION_ANCHOR_RULE=report` only against a platform
   built before it, which anchors findings to the report as RE asks. Any other value counts as unset, which holds
   private findings.

   A finding about one column, table or file names that element (`describedElementGUID`, pyegeria 6.3.8 and
   later), so on a platform with #9499 it is anchored to the column, table or file and takes its zones. This
   covers database quality checks and column verdicts whose table or column Egeria holds, and file-system content
   fingerprints and confirmed data-class matches of a cataloged data file. A platform built before #9499 ignores the
   field, and the finding describes the resource, as before.
5. **Could not check** (Egeria unreachable, or a zone, control or account read failed): refused, with
   "could not check access in Egeria (<reason>)". RE never opens by default when zones might apply.
   This is stricter than the connector, which treats an unreadable control as an unsecured zone.

A verdict's `decided_by` is attribution only: who made the call. It no longer decides who may change the element
next, so two people's decisions on one plan never lock each other out.

**Publish checks each item, twice.** At the press, an item the presser may not publish is skipped and reported as
its own result row, "not permitted · <reason>"; the rest of the press is written. The queued run checks again, as
the requester, immediately before each write and against the element it actually resolved (a component adopted
from Egeria's content pack, an element found already in Egeria, members adopted mid-write), so a zone secured
after the press, or an element the press could not see, is refused rather than written. A curator or
admin role seen at the press is carried to the run.

**Database catalog and publish.** The Catalog commit, every catalog-scope decision (depth, include or leave
out, confirm, override, clear, redeclare), the database publish and the repository publish use the same check
on the resource's own element. The schema and table elements a commit writes are not yet checked one by one. Only a press where nothing is permitted is refused
as a whole (HTTP 403 with the reason). Verdicts are checked before anything is recorded, so a refused branch
batch records nothing. The reason appears on refused rows only.

### Tags and groups in Egeria

**Decision (project owner, 2026-10-10):** "tags should be public", "Use Folio", "Yes, removing a tag removes it in
Egeria". `resource_explorer/curation_egeria.py` owns the mapping; every write goes through the outbox.

| In RE | In Egeria | Outbox kind | Destructive |
|---|---|---|---|
| a tag on a resource in Egeria | a public `InformalTag` (found by display name first; created with qualifiedName `InformalTag::<tag>` only when absent) linked by `AttachedTag` | `informal_tag_link` | no |
| removing the tag | the tag removed from the element (`remove_tag_from_element`): Egeria's `removeTagFromElement` deletes EVERY `AttachedTag` between the two ends, including copies added directly in Egeria | `informal_tag_detach` | yes |
| the resource's group | a `Folio`, qualifiedName `Folio::RE::group::<slug>` (found first, created when absent), the asset a member by `CollectionMembership` | `group_folio_membership` | no |
| leaving or changing the group, or deleting it | the membership removed (`remove_from_collection`) | `group_folio_membership_detach` | yes |

- **RE never deletes an InformalTag or a Folio.** Those are element deletes under the ISSUE-117 block; the owner
  deletes them by hand. A group delete answers with the Folio's qualifiedName and "left in Egeria".
- **Sent with the page's Publish (2026-10-11):** a tag or group change is saved in RE and checked for
  access when it is made; nothing is sent until the resource's Publish (repository, database or file system), which
  sends it as the presser. The Findable band has no send control; `POST /api/curate/egeria-sync` only takes a
  person's `retry` of one dead row (409 otherwise).
- **Only a person's press sends (round 2):** `EgeriaPublisher.publish` no longer sends tags or groups, so analysis
  auto-publish, bulk operations, resync and the CLI (all as the Daemon) never send them, nor an unlink. The presser
  is checked per item for the operations Egeria checks (curation check above); a refused item is retired unsent
  and reads "not permitted · <reason>"; the next Publish asks again. A gated report (no kept survey, no project)
  still lets the rest of the press go when the resource is already in Egeria.
- **Tag spelling:** RE keeps tags lower-case; the spelling as typed is kept in the `curate_tag_added` activity entry
  (no column), and the Publish uses the newest one as the InformalTag's displayName. The qualifiedName is
  `InformalTag::<tag>`; an existing tag is found ignoring case. A qualifiedName already taken under another
  displayName is adopted rather than failing the row.
- **Order:** a link and an unlink of the same tag (or membership) on the same asset apply in the order queued: a
  row waits (pending, no attempt counted) while an earlier opposite row is pending, being sent or retrying, so
  "unlinked" never shows while the tag is still on the asset. A change that loses a race with the drain re-reads
  the plan instead of trusting it.
- **Unlinks follow the destructive-kind rules**: a failed or lapsed unlink is dead at once
  ("not retried: destructive write · …"), the drain never re-sends it, a later sync never re-queues it, and Admin
  → Publish Queue shows no Retry on it. The person presses **retry** on the Findable band, which queues a new row.
- **Who writes:** a change in a person's request is sent inline as that person (the Caller); a left-over row is
  drained in the background as `Daemon(OUTBOX, requested_by=<the row's by>)`. Each row records its own requester
  when it is queued: a publish records its own requester, or none (then nothing is stamped); it is never borrowed
  from another decision's author.
- **Access:** the curation check (above) for each change: `UPDATE_PROPERTIES` on the resource's element plus the
  operation Egeria checks: `ADD_FEEDBACK` to tag and `DELETE_FEEDBACK` to untag
  (`validateUserForElementAddFeedback`/`DeleteFeedback`), `ATTACH` to join a group's Folio and `DETACH` to leave
  one. A refusal records nothing in RE. A group delete checks DETACH on every member first and is refused as a
  whole (403, naming the members) if any is refused; it needs a signed-in person.
- **Not yet in Egeria:** tags and the group stay in RE and are sent by the next repository, database or file
  system publish. Group changes made from the CLI (`group assign` / `unassign` / `remove`) or a CSV import take
  the same access check (the CLI refuses without a signed-in session; an import row fails with "not permitted ·
  …") and reach Egeria at the resource's next Publish.
- **Public:** Egeria 6's InformalTag has no public/private flag; "private" is only a filter on the creator. RE's
  tags are public because RE reuses a tag by name instead of creating one per person.

### Ratings and notes in Egeria

**Decision (project owner, 2026-10-11):** "It goes under the user who is logged in and entering the ratings etc. It
is also possible for another user to login and evaluate the same resource and put in different feedback." /
"Ratings and notes should be public too." / notes are never edited (a correction is a later note). A per-user
public/private choice is backlog. `resource_explorer/feedback_egeria.py` owns the mapping;
`resource_explorer/single_publish.py` is what the page's ONE Publish sends besides the report.

| In RE | In Egeria | Outbox kind | Destructive |
|---|---|---|---|
| a person's newest rated entry (stars, message) | that person's `Rating` on the asset (`add_rating_to_element`, public): StarRating by name (`FIVE_STARS` …), the message as `review`. Egeria keeps ONE rating per user per element and updates the caller's own (FeedbackHandler) | `feedback_rating` | no |
| each journal entry | one `Note` (qualifiedName `Note::RE::journal::<entry id>`, anchored to the asset) in the asset's `NoteLog` (`NoteLog::RE::<asset GUID>`, found by qualifiedName, created attached to the asset only when absent; a duplicate-name refusal adopts the existing one) | `feedback_note` | no |

- **Authorship.** Egeria records the calling user as the author, so a feedback row is sent only in its author's own
  Publish request, as that person (Caller). Rows carry `by` and live under the run id
  `Feedback::<type>::<slug>::<user>`. The background (Daemon) drain never claims a feedback row; a Caller drain
  applies one only when the row's `by` is that caller (otherwise it is handed back untouched: "waiting for its
  author's own Publish"). An admin "Retry" in Publish Queue only returns the row to pending: it still waits for its
  author's next Publish.
- **Failures are not re-sent on their own.** A failed feedback row is dead at once with Egeria's words; Egeria
  unreachable leaves "Egeria could not be reached; nothing was sent". The person's next Publish queues a new row.
- **Never an update or a delete.** RE never calls update/remove for a Note, a NoteLog or a Rating, and never
  deletes an InformalTag, Folio, Rating or Note element: those are the owner's, by hand.
- **Access.** The curation check with the operations Egeria checks for feedback, judged on the asset as the
  anchor with the person as maintainer (egeria af400039c2): a new Rating, NoteLog or Note is an anchored member
  (`validateUserForAnchorMemberCreate`, CREATE, OpenMetadataAccessSecurityConnector.java:1965-1990, called from
  OpenMetadataAPIAnchorHandler.java:357; the parent link is unchecked, MetadataElementHandler.java:2229-2313); an
  update of the caller's own Rating is feedback (`validateUserForAnchorAddFeedback`, ADD_FEEDBACK, :2224-2250, via
  OpenMetadataAPIGenericHandler.java:670-686). NoteLog and Note are not feedback types to Egeria
  (OpenMetadataAPIGenericHandler.java:672-675). So a rating asks CREATE + ADD_FEEDBACK, a note CREATE; no
  UPDATE_PROPERTIES. A refusal is a dead row "not permitted · <reason>" for that item only.
- **Documentation sources** declared on a repository are sent by its Publish too (`publish_local_doc_sources`, as
  the database and file system publishes already did).
- **Confirmed.** Line 1 of the Publish band says "confirmed" only when the publish proof's read-back found the
  report with the same annotation count (`repo_publish.confirmation`, the one "same result" function). While that
  report's own outbox rows (by the run id the proof records) are still pending, sending or backing off, it reads
  "not yet confirmed · N sending". Once they are settled the rows decide: none dead and every annotation done is
  "confirmed"; dead rows read "Egeria shows N" (N = the annotations that landed). A proof with no run rows falls
  back to the count read at publish time.
- **Counting a run (round 4):** a re-publish of the same kept survey reuses the run id, so the newest row per
  annotation stands, and "confirmed" is judged against what was queued (the outbox may cap a run), not the survey
  size. A tag or group row with no recorded requester follows the no-requester rule (open only with no zone in
  use). An access re-check Egeria cannot answer keeps the row pending ("waiting to re-check access") and is not
  tried again for five minutes; at press time it is queued, not refused. Refused feedback rows are born cancelled,
  so no retry or revive brings them back.
- **Round 5:** per annotation, done anywhere is done (the qualifiedName is the key); a lone cancelled row is "not
  sent"; a capped run reads "confirmed · N not sent (capped)" with both counts. A no-requester tag/group row waits
  during an outage like any other. A curator or admin role seen at the press is carried on the row (`portal_role`,
  from the verified caller only) and the drain re-check honours it. Feedback whose access cannot be read at the
  press reads "not sent · couldn't check access" and goes with the next Publish.
- **Refusals are decided before any row exists** (round 3): a refused tag or group change is recorded as a row
  born cancelled with its words, so no drain can send it; the drain also re-checks each tag and group row as its
  requester before sending it. One press per resource runs at a time, gated or not (409 otherwise).
- **Replaced ratings.** A person's older rating reads "replaced" only once their newer one is in Egeria; until then
  the older one still reads "published MM-DD".

### Observability (optional)

```bash
OBSERVABILITY__MLFLOW__ENABLED=true
OBSERVABILITY__MLFLOW__TRACKING_URI=http://localhost:5025
OBSERVABILITY__PHOENIX__ENABLED=true
OBSERVABILITY__PHOENIX__COLLECTOR_ENDPOINT=http://localhost:6006/v1/traces
```

Both are on by default; set `…__ENABLED=false` if you do not run that server. `MLFLOW_TRACKING_URI` and
`PHOENIX_ENDPOINT` on their own are not read.

### Value sampling (optional)

The steps that read real values from a database, data-class and reference-data matching and the JSON/XML
column profile, sample them. What they sample is resolved from four scopes, narrowest wins:

| Scope | Where it is set |
|---|---|
| Global | `SAMPLING_DEFAULTS` |
| Per resource type | `SAMPLING_BY_RESOURCE_TYPE`, keyed by `database` |
| Per database | `resource-explorer database sampling <slug> --set '<JSON>'` (and `--clear`) |
| Per run | the step's `sampling` request parameter, on a Survey Definition step or an engine action |

Each setting is a JSON object with any of these fields:
- `strategy`: `catalog_stats_only`, `head`, `random`, `systematic`, `stratified` or `full`;
- `max_rows`, `max_bytes` and `max_values`;
- `seed`, `time_budget` (seconds) and `strata_column`.

```bash
SAMPLING_DEFAULTS='{"max_rows": 5000, "time_budget": 30}'
SAMPLING_BY_RESOURCE_TYPE='{"database": {"strategy": "random"}}'
```

- **Unreadable deployment settings are ignored, never fatal.** A deployment setting that is not a JSON
  object is ignored with one warning in the log.
- **A database's own setting and a run's setting are strict.** An unknown field (for example `stratgy`) or
  a bad value is refused when it is set, never stored and quietly ignored.
- **Check what a survey will use.** `resource-explorer database sampling <slug>`, without options, shows
  each scope and what a run with no override resolves to.
- **Every result names its scope.** A survey's result records the resolved settings and which scope
  supplied them (`scope`: `global`, `resource_type`, `resource` or `run`).

---

## Settings reference

Every setting RE reads, by group. Set them in `packages/resource-explorer/.env` or in the process environment; a
value in the environment wins over `.env`. Nested settings use two underscores between levels
(`LLM__OLLAMA__MODEL`). Leave every secret empty in files you share, and set a value of your own.

### Storage

| Key | Meaning | Default |
|---|---|---|
| `PGVECTOR_HOST`, `PGVECTOR_PORT`, `PGVECTOR_DBNAME`, `PGVECTOR_USER` | The shared Postgres. | `localhost`, `5442`, `egeria_advisor`, `egeria_advisor` |
| `PGVECTOR_PASSWORD` | **Required.** RE refuses to start without it and names it. | none: set a value of your own |
| `PGVECTOR_SCHEMA` | RE's schema in that database. | `resource_explorer` |
| `PGVECTOR_MAX_CONNECTIONS`, `PGVECTOR_EF_SEARCH`, `PGVECTOR_CONNECT_TIMEOUT_SECONDS` | Connection pool size; vector search breadth; seconds to wait for a connection. | `10`, `100`, `10` |
| `REGISTRY_DATABASE_URL` | Where the registry lives. See [Database storage](#database-storage). | the shared Postgres |
| `FEEDBACK_DATABASE_URL`, `METRICS_DATABASE_URL` | Where feedback and query metrics live. | the shared Postgres |
| `RE_SCHEMA_MODE` | `auto` (RE applies schema changes at start) or `external` (RE only checks). | `auto` |

### Egeria and identities

| Key | Meaning | Default |
|---|---|---|
| `EGERIA_PLATFORM_URL`, `EGERIA_VIEW_SERVER` | The Egeria platform and view server. | `https://localhost:9443`, `qs-view-server` |
| `EGERIA_ENGINE_HOST`, `EGERIA_INTEGRATION_DAEMON` | The engine host, and the integration daemon a catalogue commit may ask to refresh. | `engine-host`, `qs-integration-daemon` |
| `EGERIA_KAFKA_ENDPOINT` | Egeria's Kafka. Nothing reads it at present. | `localhost:9092` |
| `EGERIA_PORTAL_URL` | The Egeria Portal, for links to catalogued elements. The QuickStart's is `https://localhost:8843`; the default redirects there. | `http://localhost:8885` |
| `EGERIA_ALLOWED_PLATFORM_URLS` | Further platforms a credential may be sent to, comma-separated. The configured platform is always allowed. | empty |
| `EGERIA_HOST_ALIASES` | Names that mean "this machine" when matching a resource's host. | the usual local names |
| `EGERIA_MOUNT_MAP`, `EGERIA_MOUNT_MAP_ONLY`, `EGERIA_QUICKSTART_COMPOSE_FILE` | Which host folders Egeria's platform container can see: host=container pairs; use only those pairs; the QuickStart compose file to read pairs from. | empty, `false`, empty |
| `RE_DAEMON_USER_ID`, `RE_DAEMON_USER_PASSWORD` | RE's own Egeria service account. See [RE's daemon account](#res-daemon-account). | none: set your own |
| `RE_LOGIN_DEFAULT_USER` | A user id to pre-fill on the sign-in form. Never the service account. | empty |
| `EGERIA__DEFAULT_CATALOG_ZONES`, `EGERIA__DEFAULT_SURVEY_ZONES` | Zones for new assets, as JSON lists. | empty |
| `EXPLORER_DRAFT_ZONE`, `EXPLORER_PUBLISH_ZONES` | See [Governance zones](#governance-zones). | empty |
| `EXPLORER_PRIVATE_ZONE`, `EXPLORER_PRIVATE_ZONE_SETTLE` | RE's private zone, and seconds to wait after creating its access control before publishing private work into it. | `resource-explorer-private`, `720` |
| `EXPLORER_EGERIA_PLATFORM_NAME` | Names the Egeria platform when the catalogue holds more than one. | found in the catalogue |
| `EXPLORER_ACTOR_LOOKUP_TTL`, `EXPLORER_ACTOR_LOOKUP_FAILURE_TTL`, `EXPLORER_ACTOR_LOOKUP_TIMEOUT` | Seconds to cache a person's profile lookup, to cache a failed one, and to wait for one. | `300`, `60`, `15` |
| `EGERIA_SECRETS_STORE_GUID`, `EGERIA_SECRETS_STORE_PATH_NAME`, `EGERIA_SECRETS_STORE_LOCAL_PATH` | RE's own secrets store: its Egeria element (found or created when empty), the file as Egeria sees it, and the same file as RE sees it. | empty, `/deployments/secrets/resource-explorer.omsecrets`, empty |
| `PYEGERIA_TIMEOUT_SECONDS` | Seconds pyegeria waits for one Egeria call. | `30` |
| `RE_ENGINE_HOST_ENABLED`, `RE_ENGINE_HOST_HEAL` | See [Engine host](#engine-host-resource-explorer-as-an-egeria-surveyactionengine). | `false`, `true` |

### Sign-in and sessions

| Key | Meaning | Default |
|---|---|---|
| `RE_JWT_SECRET` (or `TRELLIS_JWT_SECRET`) | Signs session tokens. Use the same value in every Trellis app. Unset, RE makes one and keeps it. | made once, kept in `TRELLIS_KEY_DIR` |
| `TRELLIS_KEY_DIR` | The folder, as a full path, for the sign-in key RE makes when none is set. In a container, a folder on a persistent volume. | `~/.config/trellis`; `/app/data/keys` in the image |
| `RE_PORTAL_SECRET` (or `TRELLIS_PORTAL_SECRET`) | The Egeria Portal's sign-on secret. Empty turns Portal sign-on off. | empty: set a value of your own |
| `RE_JWT_TTL_HOURS` | Longest session, in hours. Egeria's own token usually ends it sooner. | `8` |
| `EXPLORER_REQUIRE_LOGIN`, `EXPLORER_ANONYMOUS_READ`, `EXPLORER_PUBLIC_PATHS`, `EXPLORER_EXPOSE_OPENAPI` (or `TRELLIS_…`) | The login policy. See [Authentication](#authentication). | `true`, `false`, none, `false` |
| `FEEDBACK_ADMIN_USERS`, `FEEDBACK_ADMIN_TOKEN`, `RE_ADMIN_OPEN_WHEN_UNCONFIGURED` | Who may use the Admin page's actions. See [Admin gating](#admin-gating-who-may-do-admin-actions). | none, none (set your own), `false` |
| `RE_ROLE_CACHE_DAYS` | How many days a person's last known role is used when Egeria can't be reached at sign-in. | `7` |
| `RE_BOOTSTRAP_ADMINS` | User ids, separated by commas, who are admins on an install with no Egeria at all. Ignored unless `EGERIA_PLATFORM_URL` is set to empty. | none |
| `RE_PUBLIC_URL` | The address other machines use to reach RE. See [The web UI](#the-web-ui). | empty |
| `A2A_PUBLIC_URL`, `A2A_ALLOW_ANONYMOUS` | The address the A2A agent card advertises (needed in a container); whether the A2A server accepts callers with no identity. | the bind address, `false` |
| `RE_RUN_CREDENTIAL_TTL_SECONDS` | How long a credential given for one run is held. | `7200` |
| `RE_RUN_CREDENTIAL_INITIATE_WINDOW_SECONDS` | How long RE waits for Egeria to start a run that uses such a credential. | `90` |
| `RE_PREVIEW_CREDENTIAL_TTL_SECONDS` | Longest time your own database credential for table previews is held in memory; it is never stored, and a new sign-in asks again. | `28800` |
| `RE_PRESSER_HOLD_TTL_SECONDS` | Longest time a person's session is held to publish a run they started. | `7200` |
| `RE_DR_EGERIA_PASSWORD` | The password for `resource-explorer dr-egeria run --as <user>`. Unset, the command asks for it. | none |

### Models and retrieval

| Key | Meaning | Default |
|---|---|---|
| `EXPLORER_MODEL_TIER` | `dev`, `demo-gpu` or `demo-cpu`. See [Model tier and compile limits](#model-tier-and-compile-limits). | `dev` |
| `LLM__BACKEND` | `ollama`, `openai` or `anthropic`. | `ollama` |
| `LLM__OLLAMA__BASE_URL`, `LLM__OLLAMA__MODEL`, `LLM__OLLAMA__TEMPERATURE` | Ollama. The model overrides the tier's. | `http://localhost:11434`, the tier's model, `0.1` |
| `LLM__OPENAI__MODEL`, `LLM__ANTHROPIC__MODEL` (and `…__TEMPERATURE`) | The hosted models. Their API keys are read by the client libraries. | `gpt-4o-mini`, `claude-haiku-4-5-20251001` (`0.1`) |
| `EXPLORER_COMPILE_EVIDENCE_BUDGET_CHARS`, `EXPLORER_COMPILE_MAX_SECTIONS` | The chat's evidence limits. | the tier's, `6000` and `12` |
| `EMBEDDINGS__MODEL`, `EMBEDDINGS__DEVICE`, `EMBEDDINGS__DIMENSION` | The embedding model, the device (`auto`, `mps`, `cuda` or `cpu`) and its vector size. | `all-MiniLM-L6-v2`, `auto`, `384` |
| `RAG__TOP_K`, `RAG__MIN_SCORE`, `RAG__MAX_COLLECTIONS_PER_QUERY`, `RAG__BUDGET_TOKENS` | Retrieval: chunks per query, lowest score kept, collections searched, token budget. | `10`, `0.15`, `3`, the tier's |
| `CACHE__BACKEND`, `CACHE__TTL_SECONDS`, `CACHE__MAX_SIZE`, `CACHE__REDIS_URL` | The query cache: `memory` or `redis`. | `memory`, `3600`, `1000`, empty |
| `AGENTS__MAX_ITERATIONS`, `AGENTS__MAX_RETRIES`, `AGENTS__STREAM_RESPONSES` | The chat agent's limits. | `20`, `10`, `true` |
| `EXPLORER_CHAT_TIMEOUT_SECONDS` | Longest time one chat answer may take. | `300` |

### GitHub

| Key | Meaning | Default |
|---|---|---|
| `GITHUB_TOKEN` | A GitHub token with read scope. Without one, GitHub allows 60 requests an hour and RE warns at start. | none: set a value of your own |
| `GITHUB_WEBHOOK_SECRET` | Verifies GitHub webhooks. | none: set a value of your own |
| `GITHUB_BASE_URL` | The GitHub API. | `https://api.github.com` |
| `GITHUB__REQUESTS_PER_HOUR`, `GITHUB__RATE_LIMIT_MAX_WAIT_SECONDS` | RE's own request budget, and the longest wait for a rate limit to reset. | `5000`, `60` |
| `GITHUB__CLONE_TIMEOUT_SECONDS`, `GITHUB__REQUEST_TIMEOUT_SECONDS` | Timeouts for a clone and for one API call. | `300`, `30` |
| `GITHUB__SSL_VERIFY` | Set `false` only to get past a broken certificate chain; it is insecure. | `true` |

### Background work and Prefect

| Key | Meaning | Default |
|---|---|---|
| `PREFECT_ENABLED`, `PREFECT_API_URL`, `PREFECT_UI_URL` | Prefect, and where its API and UI are. See [Prefect](#prefect-optional-running-steps-on-a-worker). | `true`, `http://localhost:4200/api`, `http://localhost:4200` |
| `PREFECT_WORK_POOL`, `PREFECT_DISPATCH_STEPS` | The work pool, and which steps go to a worker. | `resource-explorer-pool`, empty |
| `PREFECT_STEP_TIMEOUT_SECONDS` | Longest time one dispatched step may run. | `1200` |
| `PREFECT_WORKER_LIVE_FACTOR` | A worker counts as live while its last heartbeat is within this many heartbeat intervals. | `3.0` |
| `PREFECT_ROUTE_LOCAL_STEPS` | Deprecated. Also sends in-process steps through Prefect. | `false` |
| `EXPLORER_SYNC_POOL_SIZE` | Threads for blocking Egeria and model calls inside one process. | `8` |
| `EXPLORER_EMBED_WORKER` | Runs the background worker inside the web process. `resource-explorer web --no-embed-worker` turns it off for one process. | `true` |
| `EXPLORER_RUN_QUEUE_ENABLED` | Lets this process claim queued runs. | on |
| `RUNS__FRESHNESS_SECONDS`, `RUNS__GATE_USER_RUNS`, `RUNS_PUBLISH_INLINE` | How recent a result must be for a person's new run of the same analysis to count as redundant; whether to check for that (scheduled runs are never checked); whether a run waits for its publish to reach Egeria instead of leaving it to the background outbox. Set these in the process environment. | `3600`, `true`, `false` |

### Surveys and limits

| Key | Meaning | Default |
|---|---|---|
| `SAMPLING_DEFAULTS`, `SAMPLING_BY_RESOURCE_TYPE` | Value sampling. See [Value sampling](#value-sampling-optional). | empty |
| `VALUE_PROFILE_STATEMENT_TIMEOUT_SECONDS`, `VALUE_PROFILE_TABLE_BUDGET_SECONDS` | Longest single quality-check statement; the time a table's value profile may take in total. | `60`, `300` |
| `VALUE_PROFILE_LIVE_WRITE_TABLE_SHARE`, `VALUE_PROFILE_HASHES` | When a repeat publish finds row counts moved on more than this share of tables, the run card says the database is written live; whether to take each column's value hashes (whole-table reads). | `0.25`, `false` |
| `QUALITY_CHECKS_ROW_CT_PCT_DEFAULT_THRESHOLD` | The row-count change, in percent, a proposed quality check starts with. | `10` |
| `LAYOUT_PROFILES_DIR` | One folder of this install's own layout profiles (one `<id>.yaml` each, usually extending a shipped profile). They are listed on a file system's Survey card, marked "yours", and the layout conformance step can run them. A profile that does not load, or whose id is also shipped, is listed with its reason and cannot be chosen. A leading `~` is expanded. See [Your own layout profiles](#your-own-layout-profiles). | empty: shipped profiles only |
| `LAYOUT_PROFILES_ZONES` | The Egeria zones a layout made from one of your own profiles is created in, when it is published to Egeria (comma-separated). Empty means no zones, so every Egeria user can read the layout. Never use a zone called "public" for this: a zone with no security control lets no one read, Egeria's own folder survey included. Each zone named here needs a security control that allows reading, or the publish is refused. Shipped profiles always get no zones. The rule that binds a folder always gets that folder's own zones. | empty: no zones |
| `RE_SECRET_SCAN_MAX_FILE_BYTES`, `RE_SECRET_SCAN_FILE_BUDGET_SECONDS`, `RE_SECRET_SCAN_TOTAL_BUDGET_SECONDS` | The secret scan: largest file read, time per file, time per scan. | 5 MiB, `30`, `900` |
| `RE_WALK_HASH_MAX_BYTES`, `RE_WALK_HASH_BUDGET_BYTES`, `RE_WALK_HASH_BUDGET_SECONDS` | File-system hashing: largest file hashed, total bytes and time per run. | 10 MiB, 2 GiB, `300` |
| `RE_WALK_FRESH_HOURS` | A file system's survey uses the newest list of its files when it is younger than this many hours, and doesn't list them again. `0` always lists them. **Run** on "Detail every file" itself always lists them. | `24` |
| `RE_REACH_FRESH_MINUTES` | A file system's survey uses the last passed check of who can read the folder when it is younger than this many minutes. `0` always checks. | `60` |
| `ARTIFACT_TREE_ENABLED`, `ARTIFACT_TREE_SCHEMA` | The artifact tree, and its schema. | `false`, `artifact_tree` |
| `PDF_OCR_ENABLED`, `PDF_OCR_ENGINE` | Text recognition for scanned PDFs. | `false`, `easyocr` |
| `RE_API_FETCH_ALLOW` | Hosts an API-reference fetch may reach, comma-separated. | `localhost`, `127.0.0.1`, `::1` |
| `RE_DATA_CLASSES_FILE` | A file of extra data classes, added to the shipped ones. | none |
| `RE_REATTACH_SNAPSHOT_DIR` | Where **Admin › Egeria Alignment** writes a snapshot before it applies changes. | `.resource-explorer/egeria-reattach` in your home folder |
| `RE_DR_EGERIA_DOCS_DIR` | Where the Dr.Egeria runner reads documents from. | the shipped folder |
| `RE_ISSUE_117_BLOCK_OFF` | Lifts the archive-cascade block for one database for an hour. See [Admin gating](#admin-gating-who-may-do-admin-actions). | unset: the block is on |
| `RE_OFFLINE` | Stops RE checking documentation links over the network. | off |

#### Your own layout profiles

Which layout profiles ship with pyegeria, what each recognises, whether Egeria can validate it through a published
layout template (and what the template cannot carry), and which notebook covers it is listed in pyegeria's
[Layout standards and formats](https://github.com/odpi/egeria-python/blob/main/docs/layout-standards-and-formats.md)
page. It is generated from the profiles, so it is linked here rather than copied.

Set `LAYOUT_PROFILES_DIR` to a folder and put your profiles in it, one `<id>.yaml` each. A profile of your own usually
extends a shipped one and changes only what it must: a setting, a named list, a rule it disables or replaces, or rules of
its own. It can narrow what is read, never widen it. For example:

```yaml
schema_version: 1
profile_id: my-conventions
version: 0.1.0
status: proposed
applies_to: code-repo
extends: [code-repo-conventions]
roles: [component]
relevance: {primary: [component], supporting: [], hidden: []}
settings:
  scripts-are-tooling: false
rules: []
```

- The Survey card's **Layout profiles** list shows it after the shipped profiles, marked **yours**. A line above the list
  says where your profiles are read from, or that no folder is set, or that the folder is missing or cannot be read.
- A profile that does not load is listed with the reason, and cannot be chosen. So is one whose id is also a shipped
  profile: give it an id of its own.
- So is one with a rule that can't be checked. A folder is given a pattern only when the `dirs` for the folder directly above
  name it, so a rule about any other pattern would be skipped. The reason names the rule and the pattern. If your profile
  repeats a pattern of the one it extends, use that profile's own pattern id in the rule. Otherwise, name the pattern in
  the `dirs` of the folder directly above it, and write the pattern as the whole path from the top folder.
- A run with one of your profiles records it: each profile's block in the stored result carries `config_sha256`,
  `default_configuration` (false for yours) and `overlays`, and the summary says "non-default configuration".
- One folder per RE install for now. Keeping layout profiles in Egeria comes later, as report specs did; the local folder
  stays.

### Diagrams, logs and tracing

| Key | Meaning | Default |
|---|---|---|
| `KROKI_URL`, `KROKI_TIMEOUT_SECONDS` | The Kroki server that draws database diagrams. | `http://localhost:6002`, `30` |
| `RE_LOG_LEVEL` | Log level. | `INFO` |
| `OBSERVABILITY__MLFLOW__ENABLED`, `…__TRACKING_URI`, `…__EXPERIMENT_NAME` | MLflow tracking. | `true`, `http://localhost:5025`, `project-explorer` |
| `OBSERVABILITY__PHOENIX__ENABLED`, `…__COLLECTOR_ENDPOINT`, `…__PROJECT_NAME` | Phoenix tracing. | `true`, `http://localhost:6006/v1/traces`, `resource-explorer` |
| `RE_OPENLINEAGE_TRANSPORT` | Sends OpenLineage events: `off`, `file`, `http` or `egeria`. Use `egeria` to send them to Egeria. | `off` |
| `RE_OPENLINEAGE_DAEMON` | For `egeria`: the name of the integration daemon that receives the events, such as `qs-integration-daemon`. Events go through RE's own service account. | empty |
| `RE_OPENLINEAGE_DIR`, `RE_OPENLINEAGE_URL`, `RE_OPENLINEAGE_TIMEOUT_S` | Where events go for `file` and `http`, and how long a step waits for each event, in seconds. | empty, empty, `2` |

### Set by RE; do not set

RE or its tools set these for themselves. Setting them by hand changes nothing useful or breaks something.

| Key | Why |
|---|---|
| `RE_DR_EGERIA_CHILD_TOKEN`, `RE_DR_EGERIA_CHILD_PASSWORD` | Passed by RE to the Dr.Egeria process it starts, for that process only. |
| `PREFECT__FLOW_RUN_ID` | Set by Prefect inside a flow run. |
| `PREFECT_SERVER_EPHEMERAL_ENABLED` | Forced off by RE so that Prefect never starts a stray server of its own. |
| `TRELLIS_RE_SHA`, `RE_BUILD_SHA` | The commit RE was built from, stamped by the image build. |
| `HOSTNAME` | Set by the system; you do not need to set it. |

---

## Health and logs

| Path | What it says | Who may call it |
|---|---|---|
| `GET /health` | The process is up. It does not check the database. | anyone |
| `GET /health/ready` | The registry's database answers. `503` with the reason when it does not. | anyone |
| `GET /health/hardware` | The GPUs, the PyTorch install and the device chosen. | signed-in users |
| `GET /api/bootstrap/status` | The start-up bootstrap's progress. | signed-in users |
| `GET /api/prefect/status` | Prefect's server and workers. | signed-in users |
| `GET /api/egeria/admin-status` | Whether you are an admin. | signed-in users |

**Logs.** RE logs to standard error at `RE_LOG_LEVEL` (default `INFO`). Under `make up` the log is
`logs/trellis-up/re.log`. RE also keeps the most recent 5,000 records in memory for **Admin › Observe › Logs**
(`GET /api/logs/`); that view is empty after a restart. RE writes no log file of its own. The start-up lines to
look for are in [Startup log lines](#startup-log-lines).

---

## Starting external services

### pgvector (usually already running)

In a Trellis monorepo checkout, the shared instance is normally already up — managed by `egeria-workspaces-fs`'s `compose-configs/shared-infra/shared-infra.yaml`. Check with:

```bash
docker ps --filter name=egeria-shared-postgres
```

### Standalone pgvector (from-scratch environment, Docker)

```bash
export PGVECTOR_PASSWORD="$(openssl rand -hex 24)"   # no default; RE's .env needs the same value
POSTGRES_PASSWORD="$PGVECTOR_PASSWORD" docker run -d --name resource-explorer-pgvector -p 5442:5432 \
  -e POSTGRES_DB=egeria_advisor -e POSTGRES_USER=egeria_advisor -e POSTGRES_PASSWORD \
  pgvector/pgvector:pg17
```

With egeria-workspaces' shared Postgres instead, the password is `PGVECTOR_PASSWORD` in
`compose-configs/shared-infra/.env` (generated by `gen-env.sh` on a new install).

### Ollama

```bash
ollama pull llama3.1:8b
ollama serve           # starts on :11434
```

### MLflow (optional)

```bash
mlflow server --port 5025
```

### Arize Phoenix (optional)

```bash
uvx --from arize-phoenix==23.2.0 phoenix serve    # starts on :6006
```

Phoenix is a separate program, not part of Resource Explorer's or Egeria Advisor's install. Both send it traces when it is
running and tracing is on, and work without it. The command needs only `uv`, which Trellis's own install already uses. The
first run downloads Phoenix, so it needs the network and takes a minute or so. This version, 23.2.0, is the one
tested with Trellis.

- **Traces you already have are kept.** Phoenix stores them in `~/.phoenix` by default, wherever it is installed. The first
  start of a newer Phoenix upgrades that store, and an older Phoenix may not open it afterwards. Copy the folder first if
  you might want to go back.
- **Phoenix listens on this machine only.** To let other machines or containers reach it, set `PHOENIX_HOST=0.0.0.0`.
  Phoenix then asks for sign-in and refuses traces that have no API key. Resource Explorer and Egeria Advisor do not send a
  key, so set `PHOENIX_ENABLE_AUTH=false` as well, and only on a network you trust.
- **If you installed it with `--extra phoenix`**, that extra no longer exists. Use the command above.

---

## Running with Egeria Workspaces (containers)

To run Resource Explorer in containers beside an Egeria Workspaces QuickStart, rather than as a host process, follow §2 of [Deploying, configuring and running Trellis with the Egeria QuickStart](../../../docs/deploying-trellis-with-quickstart.md). It covers the images, the environment, bring-up, the Portal tiles and how to check that it works.

---

## Running the app

```bash
# Web UI, on port 8810
uv run resource-explorer web

# Development mode with auto-reload
uv run uvicorn resource_explorer.web.app:app --reload --port 8810
```

The `resource-explorer` command has more; `resource-explorer --help` lists them all, and each has its own `--help`.

| Command | What it does |
|---|---|
| `web`, `serve` | Start the web UI; `serve` starts the A2A agent server. |
| `worker` | Run the background worker: the scheduler, the Egeria outbox, the bootstrap, Egeria resync and the clean-up of orphaned runs. |
| `login`, `whoami`, `logout` | Sign the command line in to Egeria, show who it is signed in as, or sign out. |
| `add`, `remove`, `list`, `add-docs`, `refresh`, `status` | Register, remove, list and re-index repositories; add documentation; show service health. |
| `ask`, `chat`, `tui` | Ask a question, chat, or open the full-screen terminal UI. |
| `survey`, `survey-definition` | Run a survey, or run a Survey Definition. |
| `database …`, `filesystem …` | Register and survey databases and file systems, including their sampling settings. |
| `group …`, `aliases …` | Group related resources; manage name aliases. |
| `registry …`, `repair …` | Registry records; repair a repository's registration (rename, URL, collection, investigation membership); `repair update-surveys` updates the surveys in Egeria after an upgrade, and `repair owner-logins` adds the login to owners written by an earlier release (see "Upgrading"). |
| `egeria-reset`, `egeria-recheck`, `egeria-reports` | Clear a project's cached Egeria ids after an Egeria reset; check every cached Egeria id against Egeria; show a project's latest survey annotations. |
| `prefect …` | Prefect flows, workers and deployments. |
| `export-resources`, `import-resources` | Export or import the resource inventory. |
| `dr-egeria run` | The ad hoc Dr.Egeria runner (see below). |

---

## Database storage

RE keeps its registry (registered resources, survey history, the activity log, schedules and runs) in the shared
Postgres, in its own schema `resource_explorer` of the database set by `PGVECTOR_DBNAME`. The tables are created at
first start; there is nothing to set beyond `PGVECTOR_PASSWORD`. The feedback store and the query metrics use the
same Postgres unless `FEEDBACK_DATABASE_URL` or `METRICS_DATABASE_URL` points elsewhere.

- **Back up the schema**, for example `pg_dump -h localhost -p 5442 -U egeria_advisor -n resource_explorer egeria_advisor`.
- **SQLite instead.** For a from-scratch environment without the shared Postgres, set
  `REGISTRY_DATABASE_URL=sqlite:///data/registry.db`. The file is created at first start, relative to the folder RE
  runs in; back up that file.
- **Schema changes.** By default (`RE_SCHEMA_MODE=auto`) RE adds new tables and columns when it starts. Set
  `RE_SCHEMA_MODE=external` when someone else applies schema changes; RE then checks that the schema matches this
  version and does not change it.
- `REGISTRY_DB_PATH` is not read.

---

## Adding resources

### Git repositories

```bash
uv run --package resource-explorer resource-explorer add https://github.com/org/repo
```

`add` proposes what to index, asks you to agree (or takes `--yes`), then downloads the repository and indexes it so that you
can ask questions about it. `resource-explorer refresh <slug>` brings the index up to date later.

### Discovering repos via the web UI

Adding one repo at a time by URL doesn't answer "which repos should we even be looking at." **Scouting → Discover** (shown when no repo is selected) is a general GitHub search: keyword, min stars, language, license, pushed-after, org, topic. Archived repos and forks are excluded by default. Check the ones you want, pick a target group, and **Import Selected** — registration runs in a background thread (catalog-only, no RAG ingestion) and shows up in the Activity log as it completes.

Repeat searches are worth saving as a **discovery source** (⚙ Admin → Discovery Sources, or "💾 Save as new source" right on the search) so you don't retype the same filters. Two source types:

- **search** — the same structured filters as the ad-hoc form, saved under a name.
- **list** — a manually-curated set of `github_url`s. Needed for foundations that don't fit the "one org, one search" model — Eclipse spreads 450+ projects across hundreds of distinct GitHub orgs, and LF AI & Data curates a *member list* of projects living in unrelated orgs (Egeria itself is `odpi/egeria`, nothing to do with the `lfai` org's own governance repos). A `list` source is also how you'd register your own enterprise/internal repos the same way. There's no auto-fetching of an external structured list (CNCF's `landscape.yml`, LFX Insights' API, Eclipse's own project index) yet — paste the URLs in by hand.

If you're pointed at an Enterprise GitHub instance rather than public GitHub, set `GITHUB_BASE_URL` in `.env` (for example `https://ghe.example.com/api/v3`) and restart. It is the single source: discovery, surveys and ingestion all use it, and there is no runtime override.

### Disposition and working set

After scouting a repo, **Scouting → Disposition** records whether it's worth pursuing: `undecided` (default) → `tracking` / `investigating` → `recommended`, `abandoned`, or `ignored`, with a full history of every decision, not just the latest. Fully reversible in any direction at any time — this isn't a linear workflow, so any state can move to any other. `recommended` is the positive terminal state — "decided *for* it," distinct from the group/survey/publish activity that only implies "yes" indirectly. `ignored` means passed-on-early; `abandoned` means you went further and then decided against it — kept distinct so the history reads honestly. `ignored`/`abandoned` hide the repo from the sidebar's default list (behind "Show hidden (N)") — reversible, not a delete; `recommended` stays visible, same as `tracking`/`investigating`.

Separately, each sidebar row has a working-set toggle (👁/🚫) — a personal "not in front of me right now" filter, independent of disposition. A repo someone else carried all the way to Curate can still be toggled out of your own daily view without changing its canonical disposition, and vice versa.

### PostgreSQL databases

```bash
uv run --package resource-explorer resource-explorer database register production \
  --type postgresql \
  --host db.example.com \
  --port 5432 \
  --database production \
  --name "Production DB"
```

This command stores no login. Add one with `database update-credentials`, which asks for the password and tries the
login first:

```bash
uv run --package resource-explorer resource-explorer database update-credentials production --user reader
```

Or use the web UI, which takes the login too: select **Databases** in the left sidebar → **+ Add Database**.

**Which account to register.** The *catalog identity* only — a read-only
account that can see the catalog and statistics with no table `SELECT`
(`docs/security-model.md` §2). On PostgreSQL that is `CONNECT`, `USAGE` on
the schemas of interest and, for the resilience checks, `pg_read_all_stats`.
Resource Explorer probes the account at registration and shows what it can
see; surveys that need to read rows ask for a *data identity* later, at the
point of use. Do not register an owner or superuser account for surveying.

**Where the password goes.** Into the registry. Saved passwords are encrypted
with a key that you set. Set it before you add your first database:

1. Make a key with `openssl rand -hex 32`.
2. Set it as `TRELLIS_DB_CREDENTIAL_KEY`, with the same value for the web and
   worker processes. (`RE_DB_CREDENTIAL_KEY` also works, and wins if both are set.)
3. Keep it. If you set it later, move the saved logins to it with the command
   below. If you change it from one key to another, enter each saved password
   again.

The same key is used for databases, database servers and logins saved under a
name. Set this key before you save a login.

**Moving saved logins to a new key.** After you set an encryption key for the
first time, move the logins you have already saved to it:

1. Stop the web and worker processes, before you set the key for them.
2. Copy the saved logins, with the commands under "Copying the saved logins"
   below. That copy is the only way back: removing the key later does not make
   the moved logins readable.
3. Set the key for the web and worker processes, and where you run the command.
4. Run the command with `--dry-run` first, then without:

   ```bash
   uv run --package resource-explorer resource-explorer repair move-saved-logins --dry-run
   ```

   It prints names and counts, never a password. If something goes wrong while moving, nothing is changed.
   Running it twice changes nothing more.
5. Start the web and worker processes.

If a login can't be read, it is listed and left as it is. The others are still
moved, and the command ends with exit code 3. If the logins were saved on a
computer or container with another name, run the command again with
`--former-host` and that name. Otherwise they have to be entered again. Removing a server entry also removes its databases, so don't do that to
correct a password.

Saving a login under a name needs this key to be set.

**Copying the saved logins, and putting them back.** These commands are for the
PostgreSQL registry. Use the name of your own Postgres container. The copy is
kept in a schema of its own, in the same database:

```bash
docker exec -i egeria-shared-postgres psql -v ON_ERROR_STOP=1 -U egeria_advisor -d egeria_advisor <<'SQL'
BEGIN;
CREATE SCHEMA saved_logins_copy;
CREATE TABLE saved_logins_copy.databases AS SELECT slug, db_user, db_password FROM resource_explorer.databases;
CREATE TABLE saved_logins_copy.db_servers AS SELECT slug, db_user, db_password FROM resource_explorer.db_servers;
CREATE TABLE saved_logins_copy.database_logins AS SELECT id, db_user, db_password FROM resource_explorer.database_logins;
COMMIT;
SQL
```

Resource Explorer 6.3 has no table `database_logins`. If you copy before you have
started 6.4, leave that line out here, and the line for it below.

To put the logins back, stop the web and worker processes, then:

```bash
docker exec -i egeria-shared-postgres psql -v ON_ERROR_STOP=1 -U egeria_advisor -d egeria_advisor <<'SQL'
BEGIN;
UPDATE resource_explorer.databases t SET db_user = c.db_user, db_password = c.db_password FROM saved_logins_copy.databases c WHERE t.slug = c.slug;
UPDATE resource_explorer.db_servers t SET db_user = c.db_user, db_password = c.db_password FROM saved_logins_copy.db_servers c WHERE t.slug = c.slug;
UPDATE resource_explorer.database_logins t SET db_user = c.db_user, db_password = c.db_password FROM saved_logins_copy.database_logins c WHERE t.id = c.id;
COMMIT;
SQL
```

Remove the key from the settings, then start the web and worker processes. Only
the logins go back: your databases, results and history stay as they are. Logins
that you saved or changed after the copy have to be entered again.

When you no longer need the copy, remove it with
`DROP SCHEMA saved_logins_copy CASCADE;`, because it holds saved logins.

The same credential is written, in one operation, to Resource Explorer's own secrets file for Egeria's engine host
(`EGERIA_SECRETS_STORE_LOCAL_PATH`, normally
`/deployments/secrets/resource-explorer.omsecrets` in the quickstart) so a
native Egeria survey can open the database; an edit to that file is picked
up by the next survey run without a restart. The collection name is fixed
at registration and must not be re-derived if a database is renamed.

```bash
# Encryption key for saved database passwords, from: openssl rand -hex 32
TRELLIS_DB_CREDENTIAL_KEY=…
# Host-visible path of RE's own .omsecrets projection, read by Egeria's engine host
EGERIA_SECRETS_STORE_LOCAL_PATH=/path/to/deployments/secrets/resource-explorer.omsecrets
```

---

## Surveys

### Manual survey

```bash
# Local survey only
uv run resource-explorer survey my-repo

# Local survey + publish to Egeria
uv run resource-explorer survey my-repo --publish
```

The survey writes a row to `activity_log` and updates `project_file_type_counts`. Run it again to accumulate history for the diff banner and survey history chart.

### Scheduled surveys

In the web UI, open **Analyses** for a resource, scroll to the **Schedule** section at the bottom, and set an interval per analysis. The background scheduler (started automatically with `resource-explorer web`) executes due analyses every 15 minutes.

To check what schedules are configured:

```python
from resource_explorer.registry import ProjectRegistry
r = ProjectRegistry()
print(r.get_schedules('repo', 'my-repo'))
print(r.get_due_schedules())
```

### Architecture Recovery — two new steps, and a new resource cost

Architecture Recovery (Analysis intent, `configdata/analysis_catalog.yaml`'s `architecture_recovery` entry) runs as two independent survey steps rather than one:

| Step | Reads | What it does |
|---|---|---|
| `repo_arch_detect` | a zipball checkout | Package manifests, deployment artifacts (Dockerfile/compose), and `ast-grep` code markers — the deterministic half of the recovery. |
| `repo_arch_coupling` | a zipball checkout **and** a git clone | Import and co-change coupling — proposes the components manifests and deployment files structurally can't see (shared libraries, orchestrators). Needs real `git log` history, not just a checkout. |

Both are **`fast` tier**, measured at **5.3 seconds per repo** for the whole toolchain — that number is the reason the tier is `fast` rather than `minutes`, not an aspiration. Both write into the existing `project_analysis_findings`/`project_analysis_metrics` tables under `kind="architecture_recovery"` — no new table.

**`repo_arch_coupling` is the first architecture-recovery step that clones.** Every other repo-analysis step in RE works off a zipball download (`_acquire_zipball_root`) — a snapshot of files, no `.git`. Co-change coupling needs real commit history, which a zipball doesn't have, so `repo_arch_coupling` is the first step to pull in a second resource type: `git_clone_root`. That introduces network and disk cost this feature's other step, and every zipball-only step before it, never had.

It's cheaper than a normal clone, but not free. `git_clone_root` does a **treeless clone** — `git clone --filter=blob:none --no-checkout` — which fetches commit and tree metadata but defers file *contents* to on-demand fetches, and skips checking out a working tree entirely. `--no-checkout` matters specifically: without it, a treeless clone still checks out HEAD's working tree, which under `--filter=blob:none` means fetching every blob in HEAD from the remote during clone — silently paying for exactly what the treeless filter exists to avoid. See `clone_git_root()`'s docstring in `resource_explorer/github/client.py` for the full reasoning, including why nothing downstream of this provider should read file contents out of the clone root (that triggers a blob fetch per file and erodes the whole point of treeless).

Practically, this means: sizing a deployment that will run Architecture Recovery at any scale should budget for one treeless clone per repo per `repo_arch_coupling` run, on top of the zipball download every other step already pays for — cheap per repo, but a real, new, per-run cost that wasn't part of RE's resource profile before this feature.

---

## Egeria integration

### Catalog a repository

```bash
uv run resource-explorer survey my-repo --publish
```

This runs a local survey, then calls `EgeriaPublisher` to create the repository's own `Asset` element in Egeria with file type annotations.

### Survey a database in Egeria

In the web UI, open a database survey report and click **Catalog & Survey in Egeria →**. This:
1. Creates a `PostgreSQLServer` and `PostgreSQLDatabase` element in Egeria (from templates)
2. Triggers `initiate_postgres_database_survey()` — async Egeria-native survey
3. Simultaneously runs a local schema scan for immediate display

Results from the Egeria survey appear with a ☁ badge when the survey completes (poll with **Re-survey in Egeria** button).

**Which account Egeria uses.** Egeria's engine host chooses the connection
through its security connector, for *its own* user, and Resource Explorer
cannot pass one. Until two upstream defects in that selection are fixed
(`docs/security-model.md` §5), the engine host's user must be able to see
exactly one connection per database asset — the catalog identity. A native
Postgres survey reads only the catalog and statistics, so it needs nothing
more; its most-common-values figures come from `pg_stats` and carry the
same "estimate as of the last ANALYZE" caveat as Resource Explorer's own.

### RFA lifecycle

When a survey produces `RequestForAction` annotations, they appear in the **RFAs** panel. Assign and answer them there. Answers are currently stored locally in `resource_context`; Egeria write-back is planned.

### Question catalog (Scouting "Questions" tab)

The questions shown in Scouting's **Questions** checklist tab, and the corresponding `Question` elements published to Egeria, are both generated from `docs/dr-egeria/resource_questions.csv`. See [`docs/dr-egeria/resource_questions_guide.md`](dr-egeria/resource_questions_guide.md) for the full column reference, editing workflow, and regeneration commands.

### Engine host: Resource Explorer as an Egeria SurveyActionEngine

Resource Explorer's worker can act as an Egeria **engine host**. Egeria then sees RE's Python engine as a
`SurveyActionEngine` named `ResourceExplorerSurvey`, with one request type per step RE can run (today the
database step `db_derived`, as request type `re-db-derived`). When Egeria creates an engine action for that
engine, the worker discovers it, claims it, runs the step and tells Egeria the result, the way a native engine
host does. Design: [`design-notes/DESIGN-RE-ENGINE-HOST-BY-EQUIVALENCE.md`](design-notes/DESIGN-RE-ENGINE-HOST-BY-EQUIVALENCE.md).

- **It is off unless you turn it on.** Set `RE_ENGINE_HOST_ENABLED=true` for the worker. Unset or false (the
  default), the worker starts no loop and makes no engine-host call to Egeria. Only one worker runs the loop at
  a time (the `engine-host` leader lock).
- **It acts as a daemon, never as the requester.** Every Egeria call the engine host makes runs under RE's own
  service account. The user who asked for the action is recorded on the run row as a name and is never used as
  a credential.
- **Private work is left alone.** An action whose target is a database in somebody's creator-only investigation is
  left **unclaimed** (the investigation's `visibility` decides, not its kind — a shared Personal project's
  resources are claimed, a creator-only Study's are not). The engine host is unattended, so private work never runs as the service account; its
  owner runs it from RE while signed in.
- **What it claims.** Only actions that are approved, not yet claimed, and for a request type RE declares. An
  action with no target, or a target that is not a registered database, is claimed and then completed as
  "survey-invalid" with the reason. If another host claims first, RE skips it quietly.
- **Declaring the engine in Egeria.** The eight generated documents in `docs/dr-egeria/engine-host/` (the engine,
  the library steps, the registry steps, the mixed process) are the `engine-host` bootstrap batch. Do not edit
  them; regenerate. Make sure no Java engine host lists `ResourceExplorerSurvey`, or it will race RE for every
  claim. An Egeria reset wipes the declaration. There are three ways to put it back:
  - **Admin › Repair › "Declare RE's survey engine in Egeria".** The row shows the engine's state — with the engine
    present, "declared in this Egeria · N of 8 documents applied · checked …" (the count comes from the same
    run-row read as the press's words, without a press; an unreadable history reads "documents applied: not
    known", never 0) — the self-heal setting and the price: the documents, the elements they create, who they apply
    as (RE's service account, `RE_DAEMON_USER_ID`), and how long the last run took. When N < 8 the press is offered as
    "Complete the declaration". The press asks in the page, then runs the batch once through the same lock as
    the heal. It is refused with "a bootstrap heal is already running" while one runs. It is refused without a
    write if the engine is already declared and every document is verified present in Egeria ("already declared ·
    content applied on <date> · verified present · 8 of 8 documents applied") or if Egeria cannot be checked ("… ·
    NOT verified · …"). It works whatever `RE_ENGINE_HOST_HEAL` says. The price line ends "automatic heal: on | off
    (RE_ENGINE_HOST_HEAL)".
  - **The automatic heal, on by default** (owner decision, 2026-11-07; it was opt-in
    until then). The start-up check and the 10-minute loop run the batch on their own when they find the engine
    missing. Only an explicit `RE_ENGINE_HOST_HEAL=false` (or 0/no/off) turns that off, for a deployment whose Egeria
    must not host RE's engine; they then only read whether it is there, and the survey-definition batches
    that require the engine are reported `blocked_by: engine-host` and not run.
  - **By hand**, one document at a time: `resource-explorer dr-egeria run engine-host/<doc>.md --as <user>`.
    These documents belong to a non-idempotent batch, so the runner needs `--force` for them.
  The press and the heal re-run documents that RE ran before a reset. They may, because they first verified the
  engine missing inside the heal lock. That check is made once, at the start of the pass, and covers every document
  of it. Each document's activity row records which earlier runs it set aside. A run in progress of any document
  refuses the whole pass before it starts. A pass that stops part way leaves the engine present. The press then
  **completes the batch** (2026-11-04, revised 2026-11-07): with the engine present it
  verifies EVERY document against Egeria, whatever the run history says, by its own created elements (the
  document's `Create …` qualified names). All present: skipped, "verified present". All absent: run, in order — with
  "ledger says <doc> applied on <date> but <qn> is absent: re-applying" when a run row claimed otherwise (after the
  2026-11-07 reset the run history survived and Egeria did not, and "8 of 8 documents applied" hid two documents
  that had never run). Some present, some absent: not run, named, for a person (its links are not idempotent). A
  lookup that cannot answer refuses the whole pass ("not completed: could not verify …'s elements in Egeria · nothing
  run"): undetermined is never absent. After the documents, the press and the heal run the batch's `post_heal`, the
  executor-link reconciler (`scripts/reconcile_executor_links.py --apply`): exactly one `Link Action to Action
  Executor` to `ResourceExplorerSurvey` per declared GovernanceActionType, missing ones added, duplicates removed. Run
  it by hand without `--apply` to see drift only. The Admin row carries the count without a press ("declared in this
  Egeria · 3 of 8 documents applied"); run rows are stamped with the repository's metadataCollectionId, and rows
  another repository wrote are not counted ("· N run rows from another repository ignored"). The id does NOT change
  on a database reset (Egeria keeps it in the server configuration), so the stamp guards against RE pointed at a
  different Egeria, not against a reset; the live verification above is what handles a reset.
- **A Dr.Egeria document whose commands failed is a failed document**, even when the `dr_egeria` child exits 0: the
  heal reads its summary table and stops at the first document with a FAILURE row, naming the command and Egeria's
  words (2026-11-07: nine executor links failed with "Referenced element 'ResourceExplorerSurvey' … not found" under
  "OK | ok"). A run with no summary table is not known to have worked and is not ok either.
- **After an Egeria reset**, press "Declare RE's survey engine in Egeria" FIRST if the automatic pass has not run
  yet, then the survey-definition heals: the survey-definition batches declare `"requires": ["engine-host"]`
  because their steps link to the engine, and they are blocked until it is present.
- **The declaration is checked per action type, not only per engine**. The engine host looks
  up each declared `ResourceExplorerSurvey::<request type>` by qualified name on its first sweep and then every
  twelfth (about once a minute); a card whose type is absent while the engine is present reads "not declared in this
  Egeria: the engine is, but its 're-change-rates' action type is not (engine-host document library/change_rates.md)
  · Admin › Repair › Declare…" and refuses the press, which would otherwise initiate a type Egeria does not hold (a
  500). A type never looked up is not known and stays offered.
- **What the banner means.** When the engine is verified missing (by the engine host's lookup, or by the
  bootstrap's read of it), the shell banner shows one line for everyone:
  "Resource Explorer's survey engine is not declared in this Egeria · RE-engine surveys cannot run in Egeria · an
  admin can declare it (Admin › Repair)". It reads "declaring…" while a pass declares it. Every RE-engine card
  ("Resource Explorer: derived checks", "Postgres survey then derived", the Survey Definitions "coordinated by
  Egeria") refuses before the press, with "not declared in this Egeria · runs only where the owner has declared
  the engine (Admin › Repair › Declare…) and RE's engine host is on". The line clears and the cards offer Run once
  the engine is seen: within 5 s with the engine host on, at the next 10-minute check otherwise.
- **Creator-only resources never offer an Egeria-dispatched RE survey.** A resource in a creator-only investigation
  (the investigation's visibility decides, not its kind; PersonalProject and Experiment start creator-only)
  shows no "Run in Egeria" on any RE-engine card, the mixed process included. The engine host never claims engine
  actions on creator-only resources, so such an action would wait forever. The card says "not offered: this <kind> is
  in a creator-only investigation … · Resource Explorer's own Run on the card runs it here instead". It names the investigation only to someone who may see it. The API refuses the same press with the same
  sentence (422). Egeria's own engines' cards are unchanged.

### The Dr.Egeria runner (ad hoc)

Besides the documents RE applies itself at startup (the bootstrap heal), an admin can run **one** Dr.Egeria
document on request:

```bash
uv run resource-explorer dr-egeria run <path.md>             # run it
uv run resource-explorer dr-egeria run <path.md> --dry-run   # parse and validate; list the commands; write nothing
uv run resource-explorer dr-egeria run <path.md> --force     # run a document already applied
```

`<path.md>` is a Markdown file under `docs/dr-egeria/` (or under `RE_DR_EGERIA_DOCS_DIR` if you set it). Any
other path is refused. There is also an admin route, `POST /api/bootstrap/dr-egeria/run`, with the body
`{"path": ..., "dry_run": false, "force": false}`.

- **Who may use the route.** The signed-in user must be listed in `FEEDBACK_ADMIN_USERS`. The shared
  `FEEDBACK_ADMIN_TOKEN` alone is not enough, and a dry run needs the same right. With no admin list
  configured, nobody passes. The CLI needs shell access to the host instead.
- **It runs as RE's service account**, and one activity-log row (operation `dr_egeria`) records the run, with
  one item per command and Egeria's words for each. A dry run writes nothing.
- **A repeat guard.** Dr.Egeria's *Create* and *Update* commands can be repeated safely, but link commands add a
  second relationship each time. RE names the commands that are not safe to repeat and refuses a second run of a
  document whose content it has already applied (409 from the route). `--force` (or `"force": true`) runs it on
  purpose; confirm first.
- **A verb allow-list.** Only *Create, Update, Display, View, Search, Find, Validate, Link, Attach, Add,
  Classify, Reclassify, Setup* and *Set* commands run. Everything else (Delete, Remove, Unlink, Detach,
  Declassify, Publish, Run, Process, Import and any verb added later) is refused, whatever the document says.

### Egeria Alignment (Admin → 🔄 Egeria Alignment)

*Added 2026-11-12.* This page finds and repairs drift between RE's registry and Egeria. It is the step after a
platform reset, and the check to run whenever something "published" cannot be found. The full procedure,
including the step order and the traps, is in [`egeria-operations.md`](egeria-operations.md): §2.0 for the
order after an Egeria clear, and §2.3 for each step.

- **Scan (read-only).**
  - It is the page's Re-scan button, or `GET /api/egeria/resync/scan`.
  - It runs registry SELECTs and Egeria reads, and nothing else.
  - It lists each kind of drift with its count, and splits it into repairs (a tick box) and questions for a
    person (no button).
  - A lookup that fails is listed as *undetermined*. It is never counted as drift and never cleared.
- **Apply (writes).**
  - It is "Apply selected", or `POST /api/egeria/resync/apply`, and runs only the ticked steps, always in
    dependency order.
  - The `clear_*` and `flag_*` steps write RE's registry.
  - `reauthor_survey_definitions`, `catalog_assets`, `republish_survey_results` and
    `relink_investigation_members` write to Egeria. On a shared platform these need the owner's word.
- **Unattended.** The scheduler applies only `clear_stale_assets`, `clear_orphan_publish_claims`,
  `flag_vanished_publishes` and `flag_stale_dbfs_assets`. It runs them at start and about every 600 s.
  `GET /api/egeria/resync/scheduler-status` shows its last pass. Every other step needs a person.

### Registry commands after an Egeria reset

Both commands write RE's registry only, and never Egeria. On a shared registry each one needs the owner's word.
[`egeria-operations.md`](egeria-operations.md) §2.0 gives the order they run in.

- **`resource-explorer registry record-egeria-reset --reset-at <UTC> [--old-digest … --new-digest …]`**
  - It records one reset of Egeria's metadata database, in `egeria_resets`.
  - Proof rows read before that time then read "published before the <date> reset · not in Egeria now".
  - It refuses a time in the future, or one not newer than the latest recorded reset.
  - A mistyped reset is corrected with `--supersedes <id>`.
- **`resource-explorer registry reattach-egeria-by-name`**
  - It re-attaches stored Egeria GUIDs by the qualifiedName kept beside them.
  - It is a dry run by default, and its apply carries the clear script's guards.
  - It runs **after** `scripts/clear_egeria_pointers_after_reset.py`, never before.
  - `--help` lists its options and what each answer means.

The clear script itself, `scripts/clear_egeria_pointers_after_reset.py`, is a script and not a CLI command. Its
use is in `egeria-operations.md` §2.0 step 3.

### Admin settings at a glance

| Setting | What it does |
|---|---|
| `FEEDBACK_ADMIN_USERS` | Egeria user ids who count as admin: comma-separated (`alice,bob`), a JSON list (`["alice","bob"]`), a single name, or empty for none. Whitespace is trimmed. A value that cannot be read logs one warning at startup and counts as empty (no admins); it never stops the server. Required for the Dr.Egeria runner route. |
| `FEEDBACK_ADMIN_TOKEN` | A shared secret an admin pastes once in Admin → Feedback (sent as `X-Admin-Token`). Counts as admin for the gates in "Admin gating", but not for the Dr.Egeria runner route. |
| `RE_ENGINE_HOST_ENABLED` | Turns the engine host on (see above). Default off. |
| `RE_ENGINE_HOST_HEAL` | Lets the bootstrap re-declare RE's survey engine on its own when it is missing (the `engine-host` batch). **Default on** since 2026-11-07 (owner decision); set false for a deployment whose Egeria must not host RE's engine: the engine is then re-declared only by Admin › Repair › "Declare RE's survey engine in Egeria", and the survey-definition batches that require it are reported blocked. |
| `RE_DR_EGERIA_DOCS_DIR` | Moves the folder the Dr.Egeria runner reads documents from. |
| `EXPLORER_DRAFT_ZONE`, `EXPLORER_PUBLISH_ZONES` | Optional zones RE stamps; see "Governance zones". |

| `RE_ADMIN_OPEN_WHEN_UNCONFIGURED` | Local development only: with no admin configured, lets any signed-in user take the `require_admin` actions. Default off; ignored once an admin is configured. |

Admin identity comes from the signed-in session or the admin token only. A client-sent `X-Admin-User` header is
ignored, and the Dr.Egeria runner route requires a user listed in `FEEDBACK_ADMIN_USERS`.

### Startup log lines

When the worker starts it checks the zones it stamps and writes one line for all of them:

```
zone controls: <zone> · control present · lists READ, UPDATE_PROPERTIES · DEFAULT yes · ok; <zone> · ...
```

It is logged at INFO when every zone is `ok`. If any zone's access control would lock everyone out, only
allows reading, or could not be read, the same line is logged at WARNING with a note that publishing into that
zone is refused until its control is fixed. With no zone stamped the line reads `zone controls: no zone
stamped`. The private zone is always checked, so the line normally names `resource-explorer-private`.

The worker also logs one `connector type:` line. It checks that the connector type RE stores secrets through still
names the expected provider class, and it only reads Egeria. It says `ok`, `MISMATCH` (with what it found; RE does
not repair it, and saving a secret through it may silently do nothing until the element is corrected), `not created
yet` (RE creates it when it first stores a secret) or `could not check` (with the reason).

---

## Observability

### MLflow

Visit `http://localhost:5025` to see experiment runs, query latencies, and retrieval scores. Each query creates an MLflow run automatically (non-blocking background thread).

### Arize Phoenix

Visit `http://localhost:6006` to see LLM traces, token usage, and agent spans. Instrumented via `openinference-instrumentation-beeai`.

---

## Upgrading

1. Read the upgrade notes in [`RELEASE_NOTES.md`](../../../RELEASE_NOTES.md). Resource Explorer 6.4 needs Egeria 6.4:
   if you are on Egeria 6.3, upgrade Egeria first.
2. Stop the web and worker processes.
3. Back up Resource Explorer's tables, with the name of your own Postgres container:

   ```bash
   (umask 077; docker exec egeria-shared-postgres pg_dump -U egeria_advisor -d egeria_advisor -n resource_explorer -Fc > resource-explorer-backup.dump)
   ```

   The file holds saved logins, so keep it private.
4. If you will set an encryption key for the first time, copy the saved logins, with the commands under "Copying the
   saved logins", in "PostgreSQL databases" above.
5. Get the new version, from the top folder of the repository, but don't start it yet:

   ```bash
   git pull
   uv sync
   ```

6. If you copied the saved logins in step 4, set the key and move them now: steps 3 and 4 of "Moving saved logins to a
   new key". The command that moves them comes with 6.4, so it can't be run before step 5.
7. Start the web process, and the worker process if you run one:

   ```bash
   uv run --package resource-explorer resource-explorer web   # the tables are updated at the first start
   ```

8. Update the surveys in Egeria. Resource Explorer keeps its surveys there, and an Egeria that kept its data has the
   older ones: until you update them, new steps don't run and new surveys aren't offered.

   ```bash
   uv run --package resource-explorer resource-explorer repair update-surveys --check   # says what is missing; writes nothing
   uv run --package resource-explorer resource-explorer repair update-surveys
   ```

   It writes to Egeria as Resource Explorer's service account, and sends only what is missing, so running it again is
   safe. Run it once for each Egeria, not once for each Resource Explorer that uses it. The web process sees the change
   within about five minutes.

9. Add the login to the owners that Resource Explorer wrote before. Publish now records an owner's login with the owner.
   If your Egeria kept its data, the owners from earlier releases don't have one.

   ```bash
   uv run --package resource-explorer resource-explorer repair owner-logins           # lists what it would add; writes nothing
   uv run --package resource-explorer resource-explorer repair owner-logins --apply
   ```

   It looks at repositories, databases, servers, schemas, survey reports and architecture elements that have an owner. It
   adds a login only where it can show that Resource Explorer wrote the owner: Resource Explorer's own record of writing
   it, the element's `requestedBy` naming the same person, or Resource Explorer's record that this person published the
   repository or its survey report. Everything else is listed as "not changed", with the reason. It can't tell whether someone typed the same
   owner again in Egeria afterwards. It works as Resource Explorer's service account, so it can't see what that account
   isn't allowed to read. The records are in each Resource Explorer's own database: run it once for each Resource
   Explorer that publishes to this Egeria. Add `--element <GUID>` to do one element. Running it again is safe.
   If Egeria doesn't confirm that a list was read to its end, the command says "the list may be incomplete", gives no
   totals, and ends with an error code.

**Going back.** Stop the web and worker processes, and leave them stopped. If you moved saved logins, put them back with
the second set of commands under "Copying the saved logins", and remove the key from the settings. Then check out the
older version, run `uv sync` and start it. It was tried from 6.4 back to the 6.3 Tech Preview: 6.3 works
with the tables that 6.4 added. Surveys updated in step 8 stay updated in Egeria.

The registry schema uses `CREATE TABLE IF NOT EXISTS` guards — new tables are added transparently. No manual migration steps are needed for additive changes.

---

## Troubleshooting

### "Egeria connection failed"

Check `EGERIA_PLATFORM_URL` and that your Egeria chassis is running. Test connectivity:

```bash
curl -k https://localhost:9443/open-metadata/platform-services/users/garygeeke/server-platform/origin
```

### "No module named 'resource_explorer'"

Run commands via `uv run`:

```bash
uv run resource-explorer web     # correct
resource-explorer web            # wrong — uses system Python
```

### Survey history chart not showing

The diff banner and history chart require at least 2 survey runs. Run the survey twice:

```bash
uv run resource-explorer survey my-repo
# wait a moment, then run again
uv run resource-explorer survey my-repo
```

### pgvector connection refused

Verify the shared instance is running:

```bash
docker ps --filter name=egeria-shared-postgres
psql -h localhost -p 5442 -U egeria_advisor -d egeria_advisor -c '\dn'   # should list resource_explorer schema
```

If it's down and owned by `egeria-workspaces-fs`, start it via that project's own compose file — never a new one owned by Resource Explorer. For a standalone from-scratch instance, see "Standalone pgvector" above.

### Tests failing

```bash
uv run pytest tests/ -v --tb=short
```

Pre-existing external-service tests (pgvector, Egeria, GitHub) are skipped when the services are unavailable. All core tests should pass without external services.

---

## API reference

Interactive API docs are at `http://localhost:8810/docs` when `EXPLORER_EXPOSE_OPENAPI=true`; they are off by
default.

Key endpoints:

| Method | Path | Purpose |
|--------|------|---------|
| `GET` | `/api/projects/` | List registered repos |
| `POST` | `/api/projects/{slug}/refresh` | Re-index a repo |
| `GET` | `/api/databases/` | List registered databases |
| `POST` | `/api/databases/{slug}/survey` | Run database survey |
| `GET` | `/api/egeria/{slug}/survey-report` | Get the deep survey report (from RE's registry; no Egeria needed) |
| `POST` | `/api/egeria/{slug}/survey` | Run local survey only |
| `POST` | `/api/egeria/{slug}/publish` | Run survey + publish to Egeria (accepts `{zone_names:[…]}`) |
| `GET` | `/api/egeria/{slug}/diff` | Get file count delta vs previous survey |
| `GET` | `/api/databases/{slug}/diff` | Get schema delta vs previous survey |
| `GET` | `/api/projects/{slug}/scouting-overview` | Get the light Scouting-tier overview (description, stats, lifecycle badges) |
| `POST` | `/api/projects/{slug}/scouting-scan` | Run the coarse "Repo Coarse Scout" Survey Definition (repo_health + repo_language only) |
| `POST` | `/api/projects/{slug}/analyses/{analysis_id}/run` | Run only the named analysis's sub-surveyor step(s), not the whole survey |
| `GET` | `/api/projects/{slug}/analyses/{analysis_id}/results` | Get the named analysis's latest structured results |
| `GET` | `/api/projects/{slug}/analyses/{analysis_id}/trend` | Get the named analysis's run history, for the trend chart |
| `GET` | `/api/activity/` | List activity log entries (filterable by entity_type, intent, operation, status) |
| `GET` | `/api/activity/rfas` | List open RequestForAction annotations |
| `GET` | `/api/analyses/{resource_type}` | List available analyses (`?intent=…&perspective=…`) |
| `GET` | `/api/context/{entity_type}/{slug}` | Get resource context |
| `POST` | `/api/context/{entity_type}/{slug}` | Save resource context |
| `GET` | `/api/schedules/{entity_type}/{slug}` | Get analysis schedules |
| `POST` | `/api/schedules/{entity_type}/{slug}` | Save analysis schedule |
| `POST` | `/api/query/` | Submit a question (routed by intent — includes `survey_meta`) |
