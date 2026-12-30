# Egeria Advisor: configuration guide

Egeria Advisor answers questions about Egeria and pyegeria, runs and builds reports, and helps you plan and carry out governance work in Egeria. This guide covers how to install, run and configure it. For how to use it, see the [user guide](user-guide.md). Topic guides with more detail are listed at the end.

## Install and run

1. **Install the workspace.** From the repository root, run `uv sync` once. This installs every Trellis package, Advisor included, into one shared `.venv`.
2. **Create the settings file.** Run `cp packages/egeria-advisor/.env.example packages/egeria-advisor/.env`, then set at least:
   - `PGVECTOR_PASSWORD`;
   - `EA_DAEMON_USER_ID` and `EA_DAEMON_USER_PASSWORD`;
   - `TRELLIS_JWT_SECRET`.
   See [Settings reference](#settings-reference).
3. **Pull the models** Advisor uses. See [Services it needs](#services-it-needs).
4. **Start it**, in one of these ways:
   - From the repository root, `make up-ea` starts Advisor alone and `make up` starts it with the other Trellis apps. Both check the settings and secrets first.
   - `uv run egeria-advisor-web --port 8880` runs one process, listening on `127.0.0.1`. Other options: `--host`, `--reload` (development only), `--log-level`, `--ssl-certfile` and `--ssl-keyfile`.
   - `packages/egeria-advisor/scripts/run_web.sh` loads `.env` first and listens on all interfaces on port 8880. With a certificate configured it can also serve HTTPS on 8881.
5. **Open** `http://localhost:8880` and sign in with your own Egeria user id.

The [Quick Start](user-docs/QUICK_START.md) goes through the same steps with checks for each service.

## Services it needs

| Service | Default | Needed for |
|---|---|---|
| PostgreSQL with pgvector | `localhost:5442`, database `egeria_advisor` | Everything: the knowledge base, feedback and plans. Advisor does not start without its password. |
| Egeria platform | `https://localhost:9443`, view server `qs-view-server` | Sign-in, reports, dashboards and actions. |
| Ollama | `http://localhost:11434` | Answers and planning. By default the models are `llama3.1:8b` for questions and `qwen2.5-coder:32b` for the planner. The model tier changes them. |
| MLflow (optional) | `http://localhost:5025` | Tracking query metrics. It is on by default; turn it off if you do not run MLflow. |
| Arize Phoenix (optional) | `http://localhost:6006` | Tracing. Off by default. It is a separate program: `uvx --from arize-phoenix==23.2.0 phoenix serve`. |

The embedding model, `all-MiniLM-L6-v2`, is downloaded once from Hugging Face and then used offline.

Advisor also starts two MCP servers, pyegeria's and Dr.Egeria's, and stops them when it stops. Advisor uses them as a client; it is not an MCP server itself.

## Settings reference

Advisor reads settings in this order: the environment, then `.env`, then `advisor/configdata/advisor.yaml`, then its built-in defaults. Leave every secret empty in shared files and set a value of your own.

### Database

| Key | Meaning | Default |
|---|---|---|
| `PGVECTOR_HOST`, `PGVECTOR_PORT`, `PGVECTOR_DBNAME`, `PGVECTOR_USER` | The shared Postgres. | `localhost`, `5442`, `egeria_advisor`, `egeria_advisor` |
| `PGVECTOR_PASSWORD` | **Required.** The Postgres role's password; Advisor refuses to start without it. | none: set a value of your own |
| `PGVECTOR_MAX_CONNECTIONS`, `PGVECTOR_EF_SEARCH` | Connection pool size; vector search breadth. | `10`, `128` |
| `ADVISOR_FEEDBACK_DATABASE_URL`, `ADVISOR_FEEDBACK_SCHEMA` | Where answer feedback is stored. | Advisor's own Postgres, schema `egeria_advisor` |

### Egeria and identities

| Key | Meaning | Default |
|---|---|---|
| `EGERIA_VIEW_SERVER_URL`, `EGERIA_VIEW_SERVER` | The Egeria platform and view server. Set in the environment, they override `mcp_servers.json`. | `https://localhost:9443`, `qs-view-server` |
| `EA_DAEMON_USER_ID`, `EA_DAEMON_USER_PASSWORD` | Advisor's own Egeria service account, used for background report-spec sync and for reads made with no one signed in. Never a person's account. | none: set your own |
| `EGERIA_USER`, `EGERIA_USER_PASSWORD` | pyegeria's names for running its tools in a shell. **Do not set them for Advisor**; it warns at startup if it finds them. | none |

### Sign-in, sessions and embedding

| Key | Meaning | Default |
|---|---|---|
| `TRELLIS_JWT_SECRET` (or `ADVISOR_JWT_SECRET`) | Signs session tokens. Use the same value in every Trellis app so that one sign-in works in all of them. If it is unset, Advisor makes one and keeps it. If it cannot, it does not start and says what to set. | made once, kept in `TRELLIS_KEY_DIR` |
| `TRELLIS_KEY_DIR` | The folder, as a full path, for the sign-in key Advisor makes when none is set. In a container, a folder on a persistent volume. | `~/.config/trellis`; `/app/data/keys` in the image |
| `TRELLIS_PORTAL_SECRET` (or `ADVISOR_PORTAL_SECRET`) | The Egeria Portal's sign-on secret. Empty turns Portal sign-on off. | empty |
| `TRELLIS_SERVICE_ACCOUNTS`, `RE_DAEMON_USER_ID` | Egeria ids that no person may sign in as. | empty |
| `TRELLIS_REQUIRE_LOGIN`, `TRELLIS_ANONYMOUS_READ`, `TRELLIS_EXPOSE_OPENAPI`, `TRELLIS_PUBLIC_PATHS` (or the same names starting `ADVISOR_`) | The shared Trellis login policy. Anonymous reads are for development only. | `true`, `false`, `false`, none |
| `TRELLIS_ADMIN_USERS`, `TRELLIS_ADMIN_TOKEN` (or the same names starting `ADVISOR_`) | Who may use the admin page and feedback analysis. With neither set, nobody can use them. | none |
| `ADVISOR_LOGIN_DEFAULT_USER` | A user id to pre-fill on the sign-in form. | empty |
| `ADVISOR_EMBED_ORIGINS` | Origins allowed to embed Advisor, such as Trellis Studio, comma-separated. | includes `http://localhost:8840` |
| `ADVISOR_EXTRA_CORS_ORIGINS` | Extra origins allowed to call the API from a browser. | empty |

### Models

| Key | Meaning | Default |
|---|---|---|
| `ADVISOR_MODEL_TIER` | `dev`, `demo-gpu` or `demo-cpu`. Sets the models, context size and maximum answer length together. | `dev` |
| `OLLAMA_BASE_URL` | Where Ollama is. | `http://localhost:11434` |
| `OLLAMA_MODEL` | Overrides the tier's question model, which answers questions about code too. | `llama3.1:8b` |
| `OLLAMA_TEMPERATURE` | Sampling temperature. | `0.3` (from `advisor.yaml`) |
| `EMBEDDING_MODEL` | The sentence-embedding model. | `all-MiniLM-L6-v2` |

### Data and cache

| Key | Meaning | Default |
|---|---|---|
| `ADVISOR_DATA_PATH` | Where Advisor keeps its writable state. It must be outside any git checkout. | `egeria-advisor-data` in your home folder |
| `ADVISOR_CACHE_DIR` | Embedding and analytics cache. | `cache` under the data path |
| `ADVISOR_EGERIA_PYTHON_PATH` | Your egeria-python source checkout, used when building the knowledge base. | set it to your checkout |
| `EGERIA_WORKSPACES` | Your egeria-workspaces checkout, used to find Dr.Egeria. | found beside the trellis checkout |
| `EGERIA_ROOT_PATH` (or `PYEGERIA_ROOT_PATH`) | Dr.Egeria's root folder. | the QuickStart exchange folder in egeria-workspaces |

Planning work is kept in your home folder: plans under `egeria-plans/` and session transcripts under `egeria-plans/sessions/`.

### Report specs and dashboards

| Key | Meaning | Default |
|---|---|---|
| `ADVISOR_REPORT_SPEC_FOLDERS` (or `PYEGERIA_REPORT_SPEC_FOLDERS`) | Egeria folders Advisor syncs report specs from. | `ReportSpecFolder::Consumer::EgeriaAdvisor` |
| `PYEGERIA_REPORT_SPEC_CACHE_DIR` | The report-spec cache. Advisor sets it if you do not. | under the data path |
| `PYEGERIA_USER_REPORT_SPECS_DIR` | A folder of your own report specs. | `config/report_specs` in the package |
| `ADVISOR_DASHBOARD_FOLDER` | The Egeria folder for dashboards authored in Advisor. | `DashboardFolder::Consumer::EgeriaAdvisor` |

### MCP servers

| Key | Meaning | Default |
|---|---|---|
| `ADVISOR_PYEGERIA_MCP_COMMAND`, `ADVISOR_DR_EGERIA_MCP_COMMAND` | The command that starts each MCP server. | found automatically |
| `ADVISOR_MCP_TOOL_TIMEOUT` | Seconds to wait for one MCP tool call. | `60` |

### Observability

| Key | Meaning | Default |
|---|---|---|
| `MLFLOW_ENABLE_TRACKING`, `MLFLOW_TRACKING_URI`, `MLFLOW_EXPERIMENT_NAME` | MLflow tracking. The `.env.example` shows port 5000; the code's default is 5025. | `true`, `http://localhost:5025`, `egeria-advisor` |
| `PHOENIX_ENABLE`, `PHOENIX_COLLECTOR_ENDPOINT` | Phoenix tracing. | `false`, `http://localhost:6006/v1/traces` |
| `ADVISOR_LOG_LEVEL` | Log level. | `INFO` |

### The web server script

`scripts/run_web.sh` reads these keys: `ADVISOR_BIND_HOST` (`0.0.0.0`), `ADVISOR_HTTP_PORT` (`8880`), `ADVISOR_HTTPS_PORT` (`8881`), `ADVISOR_SSL_CERTFILE` and `ADVISOR_SSL_KEYFILE`.

## Configuration files

These files are in `packages/egeria-advisor/advisor/configdata/`. The topic guides write this folder as `advisor/configdata/`, from `packages/egeria-advisor`.

| File | What it holds |
|---|---|
| `advisor.yaml` | Models, retrieval, the data and plan folders, session length and logging defaults. |
| `routing.yaml` | How questions are routed. See the [routing guide](user-docs/DATA_DRIVEN_ROUTING_GUIDE.md). |
| `routing_policies.yaml` | Routing policies by intent. |
| `mcp_servers.json` | The MCP servers Advisor starts, and their settings. |
| `dr_egeria_actions.yaml` | The Dr.Egeria actions Advisor can draft. |
| `perspectives.csv` | The roles offered in the "As:" bar. |

## Identities

- **You sign in as yourself.** Advisor uses your Egeria password once to get a token, and does not keep the password. Answers that Advisor gets from Egeria run as you, so you see only what Egeria lets you see. Sessions last up to eight hours, and never longer than your Egeria token allows. The command line keeps its own sign-in, made with `egeria-advisor login`.
- **Advisor's service account** (`EA_DAEMON_USER_ID`) is used only for background work: report-spec sync, and reads made with no one signed in. No person may sign in with it, and Advisor refuses sign-ins from any id in `TRELLIS_SERVICE_ACCOUNTS`.
- **The MCP tools do not yet run as you.** Where Advisor would have used one for your question, it tells you, and answers without it.
- **Admins** are the users in `TRELLIS_ADMIN_USERS` (or `ADVISOR_ADMIN_USERS`), or callers holding the admin token. Only they can open the admin page and the feedback analysis.

## Health, status and logs

- `GET /health` is public. It shows that Advisor is running and which report-spec authoring settings are on.
- `GET /health/hardware` shows the compute device and memory. You must be signed in.
- `GET /api/status` shows the MCP set-up and the knowledge-base counts.
- The admin page, `/admin`, shows the health of each collection and runs maintenance jobs.
- Advisor logs to standard error. Under `make up` the log is in `logs/trellis-up/`, one file per app.

## Topic guides

These guides in [`user-docs/`](user-docs/) cover setting up and running Advisor. Some are history records; they are kept for reference and marked as such.

| Guide | What it covers |
|---|---|
| [Quick Start](user-docs/QUICK_START.md) | Services, settings, starting the web UI and a first question. |
| [Ollama setup](user-docs/ollama-setup-guide.md) | Installing Ollama and pulling the models. |
| [Collection maintenance](user-docs/COLLECTION_MAINTENANCE_GUIDE.md) | The knowledge-base collections and how to keep them healthy. The collection count in it is out of date. |
| [Repository updates and incremental indexing](user-docs/REPO_UPDATE_GUIDE.md) | Re-cloning source repositories and re-indexing what changed. Its configuration path is out of date (see [Configuration files](#configuration-files)). |
| [Data-driven routing](user-docs/DATA_DRIVEN_ROUTING_GUIDE.md) | Changing how questions are routed by editing `routing.yaml`. Its file path is out of date. |
| [RAG tuning](user-docs/RAG_TUNING_GUIDE.md) | Diagnosing and tuning weak answers. Some scripts it names no longer exist. |
| [MLflow tracking for the conversation agent](user-docs/MLFLOW_AGENT_TRACKING.md) | The per-query metrics logged to MLflow. |
| [Enhanced MLflow tracking](user-docs/MLFLOW_ENHANCED_TRACKING.md) | Resource and accuracy metrics, and their MLflow settings. |
| [Testing](user-docs/TESTING_GUIDE.md) | The end-to-end script and the test suites (for developers). |
| [MCP integration](user-docs/MCP_INTEGRATION_GUIDE.md) | **Superseded.** A snapshot of the early MCP set-up. |
| [ONNX migration](user-docs/ONNX_MIGRATION_GUIDE.md) | **History.** An embedding back-end that was evaluated and not adopted. |
| [MLflow experiment tracking plan](user-docs/mlflow-experiment-tracking-guide.md) | **History.** An early plan; the two MLflow guides above describe what was built. |
| [Monitoring dashboard design](user-docs/MONITORING_DASHBOARD_DESIGN.md) | **History.** Now built as the admin page and the terminal dashboard. |
| [Re-ingestion runbook](user-docs/PHASE3_EXECUTION_GUIDE.md) | **History.** A one-time runbook, already run. |
| [Quality improvement](user-docs/QUALITY_IMPROVEMENT_GUIDE.md) | **History.** An analysis from early 2026. |
