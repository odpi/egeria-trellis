# Resource Explorer

**Resource Explorer** discovers, understands, and catalogs information resources — Git repositories, PostgreSQL databases, and file systems — using [Egeria](https://egeria-project.org/) as the central metadata catalog.

> Successor to [Project Explorer](https://github.com/LF-AI/project-explorer). Egeria-first architecture; Egeria is **required** — it is both the catalog of record and, since 2026-09-04, the identity provider you sign in against.

---

## Quick Start

New to Trellis? Follow the [workspace quickstart](../../QUICKSTART.md). It gets this app running from a fresh clone,
including Postgres and Ollama. You need a running Egeria platform first: you sign in with an Egeria account.

If you know your way round, these are the same steps in short. Run them from the top of the repository:

```bash
uv sync
cp packages/resource-explorer/.env.example packages/resource-explorer/.env
# In that file, set PGVECTOR_PASSWORD, GITHUB_TOKEN, EGERIA_PLATFORM_URL, EGERIA_VIEW_SERVER,
# RE_DAEMON_USER_ID and RE_DAEMON_USER_PASSWORD. The quickstart says where each one comes from.

make up-re                    # checks the settings, then starts http://localhost:8810
```

The services it needs:
```bash
# pgvector — shared with Egeria Advisor's egeria_advisor Postgres database (port 5442).
#
# With egeria-workspaces (recommended if you have it): the shared Postgres container
# (egeria-shared-postgres, from egeria-workspaces-fs's
# compose-configs/shared-infra/shared-infra.yaml) is normally already running, and its
# init script already creates the egeria_advisor role/database + vector extension.
# You still need to create Resource Explorer's own named schema once:
docker exec egeria-shared-postgres psql -U egeria_advisor -d egeria_advisor \
  -c 'CREATE SCHEMA IF NOT EXISTS resource_explorer AUTHORIZATION egeria_advisor;'

# Without egeria-workspaces (standalone/from-scratch): create your own container, then
# the same schema against it:
# There is no default password: choose one and put the same value in RE's .env as PGVECTOR_PASSWORD.
export PGVECTOR_PASSWORD="$(openssl rand -hex 24)"
POSTGRES_PASSWORD="$PGVECTOR_PASSWORD" docker run -d --name trellis-postgres -p 5442:5432 -e POSTGRES_DB=egeria_advisor -e POSTGRES_USER=egeria_advisor -e POSTGRES_PASSWORD pgvector/pgvector:pg17
docker exec trellis-postgres psql -U egeria_advisor -d egeria_advisor \
  -c 'CREATE SCHEMA IF NOT EXISTS resource_explorer AUTHORIZATION egeria_advisor;'

# Ollama (default LLM backend) — install from https://ollama.com if not already present
ollama serve &                # skip if already running as a background service
ollama pull llama3.1:8b
```

No separate table migration step is needed beyond the schema creation above — Resource
Explorer's vector tables are per-project (`{project_slug}_{collection_type}`) inside the
`resource_explorer` schema and provision themselves lazily the first time a project is
scouted/surveyed (`auto_provision_on_insert=True`), same as its registry tables (projects,
stats, etc.), which self-create on first use. The *schema* itself is different from those
tables — `CREATE SCHEMA IF NOT EXISTS` only runs the first time something actually connects
through `PgVectorStore`, so don't count on it existing before you've triggered real RE usage;
run the explicit command above so it's there from the start.

---

## What it does

Work is organised by **intent**. There are eight canonical intents (the strings used in the activity
log, UI filters and analysis catalog; the count is checked against `configdata/analysis_catalog.yaml`
and `CLAUDE.md` rule 17). The Next UI also has a framing stage, **Investigation**, which is not an
intent.

| Intent | Description |
|--------|-------------|
| **Scouting** | Fast broad inventory across many resources |
| **Discovery** | Cheap derivation over what Scouting collected, to decide what is worth a deeper look |
| **Assessment** | Scored evaluation of a resource against criteria (security, documentation, CI quality) |
| **Analysis** | Structural and quantitative results a person can look at (architecture recovery, schema, dependencies) |
| **Enrichment** | Provide human context; answer open RequestForAction annotations |
| **Understanding** | Visualise and explain what the surveys revealed |
| **Curate** | Ongoing curatorial work: tags, feedback, publishing to Egeria |
| **Automate** | Recurring watch-for-changes and notifications |

---

## Documentation

| Document | Audience |
|----------|----------|
| [docs/user-guide.md](docs/user-guide.md) | Daily users: web UI walkthrough, chat, intents |
| [docs/Architecture.md](docs/Architecture.md) | Developers: module map, query/survey flows, key design decisions |
| [docs/configuration-guide.md](docs/configuration-guide.md) | Operators: installation, every setting, Egeria setup, scheduling, health and logs, troubleshooting |
| [docs/survey-model.md](docs/survey-model.md) | Architects: the survey/activity/annotation model (read before architectural changes) |
| [docs/surveyor-reference.md](docs/surveyor-reference.md) | Developers: surveyor API reference |
| [docs/architecture-recovery.md](docs/architecture-recovery.md) | Developers: architecture recovery design (consolidated 2026-09-03) |
| [docs/filesystem-and-database-surveying.md](docs/filesystem-and-database-surveying.md) | Developers: file-system and PostgreSQL surveying |
| [docs/README.md](docs/README.md) | Everyone: index of all documents under `docs/` |
| [docs/Backlog.md](docs/Backlog.md) | Anyone: what is being worked on and what is deliberately closed |
| [docs/archive/](docs/archive/README.md) | Historians: finished work, and the test used to decide it was finished |

---

## CLI reference

The post-reset clean-up script is run from this directory as
`uv run python scripts/clear_egeria_pointers_after_reset.py …` (dry run first; it prints the exact `to apply:` line).
A bare `python scripts/…` call fails with ModuleNotFoundError on the `catalogue_commit` import.

```bash
uv run --package resource-explorer resource-explorer --help

# The rest leave out "uv run --package resource-explorer" to be shorter.

# Add resources
resource-explorer add https://github.com/org/repo      # a repository
resource-explorer database register mydb --type postgresql --host localhost --port 5432 --database mydb
resource-explorer database update-credentials mydb --user reader   # asks for the password

# Survey
resource-explorer survey <slug>          # full local survey
resource-explorer survey <slug> --publish  # survey + publish to Egeria

# Web + agents
resource-explorer web      # FastAPI web UI on :8810
resource-explorer serve    # A2A agent server
resource-explorer chat     # interactive CLI chat
```

---

## Tech stack

Python 3.12+, FastAPI, PostgreSQL/pgvector (registry + vector store, shared with Egeria Advisor), pyegeria, psycopg2, BeeAI, Ollama (default LLM), Tailwind CSS, Plotly.js.
