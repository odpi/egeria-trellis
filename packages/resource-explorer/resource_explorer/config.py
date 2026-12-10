"""Pydantic settings. For each setting, the first of these that gives it a value wins:

1. an environment variable (the field's alias, or its name);
2. .env (`_ENV_FILE_CONFIG`, for the classes that declare it);
3. configdata/explorer.yaml, for the sections it has (`_YamlBacked`, project owner's decision, 2026-12-08);
4. the default written here.

The yaml's values match these defaults, so reading it changes nothing until someone edits it. A `${NAME:default}`
value in it names an environment variable the setting already reads; the yaml supplies only the default."""
from __future__ import annotations

import functools
import logging
import os
import re
from pathlib import Path
import json
from typing import Annotated, Any, ClassVar, Optional

from pydantic import AliasChoices, BaseModel, BeforeValidator, Field, field_validator, model_validator
from pydantic.fields import FieldInfo
from pydantic_settings import BaseSettings, NoDecode, PydanticBaseSettingsSource, SettingsConfigDict

log = logging.getLogger(__name__)

# The package's own .env, resolved absolutely. env_file used to be the bare
# relative string ".env", which pydantic-settings resolves against the
# *process working directory* — so it only loaded when a command happened to
# be run from packages/resource-explorer. `make re-web` launches from the
# workspace root, so the web app silently ran with NO GITHUB_TOKEN: 60
# anonymous API requests an hour instead of 5000, and admin-only response
# fields (security_and_analysis) absent, which the security_features analysis
# then reported as "invisible for a repo you do not own" — about repos the
# user does own. Found 2026-08-31. The cwd-relative ".env" is kept as the
# second entry so a deployment can still override per-directory; later files
# win in pydantic-settings.
_PACKAGE_ENV = Path(__file__).resolve().parents[1] / ".env"
_ENV_FILES = (_PACKAGE_ENV, ".env")

# Every nested *Config class below is instantiated independently via
# Field(default_factory=...) on ExplorerConfig — pydantic-settings does
# NOT cascade a parent's env_file down into nested BaseSettings models
# constructed this way. Only ExplorerConfig itself declared env_file
# below, historically, which meant .env support silently never worked
# for ANY of these classes' own fields (GITHUB_TOKEN, EGERIA_*,
# KROKI_URL, FEEDBACK_ADMIN_TOKEN, ...) despite .env.example's own
# instructions to edit .env — only real exported process env vars ever
# took effect. Found 2026-08-10 while wiring up feedback-admin access.
# Fixed by giving every nested class the same env_file declaration;
# extra="ignore" is required alongside it since each class will now see
# the *whole* .env file, including keys meant for its sibling configs.
_ENV_FILE_CONFIG = SettingsConfigDict(
    populate_by_name=True, env_file=_ENV_FILES, env_file_encoding="utf-8", extra="ignore",
)


#: configdata/explorer.yaml, read at runtime (one layer above the code defaults; see the module docstring).
EXPLORER_YAML = Path(__file__).resolve().parent / "configdata" / "explorer.yaml"
_ENV_REF = re.compile(r"^\$\{(\w+):(.*)\}$")


@functools.lru_cache(maxsize=1)
def explorer_yaml() -> dict:
    """The yaml as a dict, read once per process; {} when it is missing or cannot be read (logged), so the settings
    fall back to the code defaults rather than failing to start."""
    try:
        import yaml

        data = yaml.safe_load(EXPLORER_YAML.read_text(encoding="utf-8"))
    except FileNotFoundError:
        log.warning("configdata/explorer.yaml is missing; using the built-in defaults")
        return {}
    except Exception:
        log.warning("configdata/explorer.yaml could not be read; using the built-in defaults", exc_info=True)
        return {}
    return data if isinstance(data, dict) else {}


def yaml_value(value: Any) -> Any:
    """A yaml value as a setting's default: `${NAME:default}` gives `default` (NAME is the environment variable the
    setting itself reads, a higher layer); anything else is itself."""
    m = _ENV_REF.match(value) if isinstance(value, str) else None
    return m.group(2) if m else value


def yaml_section(path: tuple[str, ...]) -> dict:
    """The scalar values of one yaml section (nested sections are their own classes' business)."""
    node: Any = explorer_yaml()
    for key in path:
        node = node.get(key) if isinstance(node, dict) else None
    return {k: yaml_value(v) for k, v in node.items() if not isinstance(v, dict)} if isinstance(node, dict) else {}


class YamlSectionSource(PydanticBaseSettingsSource):
    """A settings source for one yaml section: the class's fields that the section names, keyed as pydantic reads
    them (alias first). Unknown keys are ignored here; a test pins that the yaml names only real fields."""

    def get_field_value(self, field: FieldInfo, field_name: str) -> tuple[Any, str, bool]:
        values = yaml_section(getattr(self.settings_cls, "yaml_path", ()))
        return values.get(field_name), field_name, False

    def __call__(self) -> dict[str, Any]:
        values = yaml_section(getattr(self.settings_cls, "yaml_path", ()))
        return {(f.alias or name): values[name] for name, f in self.settings_cls.model_fields.items() if name in values}


class _YamlBacked(BaseSettings):
    """A settings class with a section in configdata/explorer.yaml (`yaml_path`): the yaml sits above the code
    defaults and below the environment and .env."""

    yaml_path: ClassVar[tuple[str, ...]] = ()

    @classmethod
    def settings_customise_sources(cls, settings_cls, init_settings, env_settings, dotenv_settings,
                                   file_secret_settings):
        return init_settings, env_settings, dotenv_settings, file_secret_settings, YamlSectionSource(settings_cls)


#: Where a setting's value came from, in the words a settings view shows (`setting_source`).
SOURCE_ENV, SOURCE_DOTENV, SOURCE_YAML, SOURCE_DEFAULT = (
    "set in the environment", "set in .env", "set in explorer.yaml", "default")


def setting_source(section: BaseSettings, name: str) -> str:
    """Which layer gave `section.name` its value: the environment, .env, explorer.yaml or the default written here,
    in the order they win (the module docstring). A settings view shows it beside the value (review of the
    explorer.yaml change: a value from the file must say so, not "default" or "set in the environment").
    Reads names only, never prints a value."""
    if name not in section.model_fields_set:
        return SOURCE_DEFAULT
    field = type(section).model_fields[name]
    names = {n.lower() for n in (name, field.alias) if n}
    if any(k.lower() in names for k in os.environ):
        return SOURCE_ENV
    env_files = section.model_config.get("env_file") or ()
    for path in ([env_files] if isinstance(env_files, (str, Path)) else env_files):
        try:
            from dotenv import dotenv_values

            if Path(path).is_file() and any(k.lower() in names for k in dotenv_values(path)):
                return SOURCE_DOTENV
        except Exception:
            continue
    if isinstance(section, _YamlBacked) and name in yaml_section(type(section).yaml_path):
        return SOURCE_YAML
    return SOURCE_ENV


def parse_str_list(value: Any, setting: str = "setting") -> list[str]:
    """Read a list-of-names setting from an env value without ever raising.

    pydantic-settings parses a plain ``list[str]`` from the environment as JSON, so
    ``FEEDBACK_ADMIN_USERS=peterprofile`` crashed the whole web process at startup (2026-10-14). Accepted:
    a JSON list, a comma-separated list, a single name, or empty. Entries are trimmed and empties dropped.
    A value that cannot be read logs ONE warning and gives ``[]`` (fail closed: nothing listed).
    """
    if value is None:
        return []
    if isinstance(value, (list, tuple, set)):
        items = list(value)
    elif isinstance(value, str):
        text = value.strip()
        if text.startswith("["):
            try:
                items = json.loads(text)
            except ValueError:
                log.warning("%s: could not read %r as a JSON list; treating it as empty (no entries)", setting, value)
                return []
            if not isinstance(items, list):
                log.warning("%s: %r is not a list; treating it as empty (no entries)", setting, value)
                return []
        elif text.startswith(("{", '"', "'")) or "[" in text or "]" in text:
            log.warning("%s: could not read %r; use a JSON list or comma-separated names. Treating it as empty.",
                        setting, value)
            return []
        else:
            items = text.split(",")
    else:
        log.warning("%s: could not read a %s value; treating it as empty (no entries)", setting, type(value).__name__)
        return []
    out: list[str] = []
    for item in items:
        if not isinstance(item, (str, int)) or isinstance(item, bool):
            log.warning("%s: ignoring an entry that is not a name: %r", setting, item)
            continue
        name = str(item).strip()
        if name:
            out.append(name)
    return out


#: A list of names that reads JSON, comma-separated, a single name or empty from the environment.
NameList = Annotated[list[str], NoDecode, BeforeValidator(lambda v, info: parse_str_list(v, info.field_name or "setting"))]


class PgVectorConfig(BaseSettings):
    """Connection to the shared egeria_advisor Postgres/pgvector instance.

    Same physical database Egeria Advisor uses (host=localhost port=5442
    dbname=egeria_advisor) — see egeria-advisor/advisor/config.py:242-246 —
    but RE's tables live in their own `resource_explorer` schema (migration
    plan decision D1), namespaced away from EA's flat `public` schema.
    Defaults match the shared instance managed by egeria-workspaces-fs's
    compose-configs/shared-infra/shared-infra.yaml; override via env for a
    from-scratch environment that doesn't have it.
    """
    host: str = Field(default="localhost", alias="PGVECTOR_HOST")
    port: int = Field(default=5442, alias="PGVECTOR_PORT")
    dbname: str = Field(default="egeria_advisor", alias="PGVECTOR_DBNAME")
    # NOT named "user": with populate_by_name=True, pydantic-settings also
    # accepts the bare field name as an env var — and the near-universal
    # shell env var $USER (e.g. $USER=dwolfson) silently won any real
    # PGVECTOR_USER default, which is exactly what happened during Phase 1
    # live verification. db_user avoids the collision outright.
    db_user: str = Field(default="egeria_advisor", alias="PGVECTOR_USER")
    # No default (TR-12, 2026-11-15): it used to be "advisor", so a deployment that set nothing ran on a password
    # written in this repository. Unset, every shared-Postgres user refuses at use and names the variable.
    password: str = Field(default="", alias="PGVECTOR_PASSWORD")
    schema_name: str = Field(default="resource_explorer", alias="PGVECTOR_SCHEMA")
    max_connections: int = Field(default=10, alias="PGVECTOR_MAX_CONNECTIONS")
    ef_search: int = Field(default=100, alias="PGVECTOR_EF_SEARCH")
    # Bounds psycopg2's own connect() (libpq's connect_timeout, seconds) so a
    # hung TCP/DNS/SSL negotiation raises OperationalError instead of
    # blocking the calling thread forever. Added 2026-09-13 after the :8810
    # incident where ThreadedConnectionPool's underlying psycopg2.connect
    # never returned and never raised — see trellis_vectorstore/pg.py's
    # connect() and the incident note in web/routes/query.py's history.
    connect_timeout_seconds: int = Field(default=10, alias="PGVECTOR_CONNECT_TIMEOUT_SECONDS")

    model_config = _ENV_FILE_CONFIG


# --- Model tiers ------------------------------------------------------------
#
# runtime-architecture-plan.md §5 / commit 1dede05: neither RE nor Egeria
# Advisor set Ollama's `num_ctx`, so a model loaded at its full default
# context window (131k for llama3.1:8b, ~22 GB) regardless of what a task
# actually needed. A tier resolves, per machine profile, the Ollama model,
# the `num_ctx` ceiling, and the RAG retrieval context budget (the measured
# time-to-first-token lever — see the plan's "Target environments and what
# was measured" section).
#
# This mirrors egeria-advisor/advisor/config.py's TIER_PRESETS /
# resolve_model_tier / resolve_llm_tier_config — same tier names, same
# num_ctx/budget values, same override precedence — so the two apps
# converge rather than drift (see trellis/CLAUDE.md), and a future
# extraction of this table into a shared trellis-* package is mechanical.
# The one structural difference: RE has a single Ollama model slot (no
# separate query/code/planning models), so each preset carries a flat
# `model` instead of EA's per-slot `models` dict.
#
# `dev`'s "model" entry is intentionally None: dev keeps today's
# behaviour — whatever OllamaConfig.model already resolved to (its class
# default, or an explicit LLM__OLLAMA__MODEL env override) — not a fixed
# preset value. Likewise `rag_context_budget_tokens: None` for dev means no
# new token-based RAG cutoff is introduced; build_context() joins every
# retrieved chunk unchanged, exactly as it does today.
#
# The compile limits (`compile_evidence_budget_chars`, `compile_max_sections`)
# are per-tier too: the characters of stored-analysis evidence the chat
# compiles into a prompt, and how many ranked sections compete for them. Both
# are 6000 / 12 on every tier today (measured 2026-09-09, see
# context_compile.MAX_EVIDENCE_SECTIONS). Override with
# EXPLORER_COMPILE_EVIDENCE_BUDGET_CHARS / EXPLORER_COMPILE_MAX_SECTIONS;
# 0 for the section cap means no cap. Anyone lowering `num_ctx` should lower
# the budget with it (docs/configuration-guide.md).
DEFAULT_MODEL_TIER = "dev"

TIER_PRESETS: dict[str, dict[str, Any]] = {
    "dev": {
        "num_ctx": 32768,
        "rag_context_budget_tokens": None,
        "model": None,
        "compile_evidence_budget_chars": 6000,
        "compile_max_sections": 12,
    },
    "demo-gpu": {
        "num_ctx": 8192,
        "rag_context_budget_tokens": 2000,
        "model": "llama3.1:8b",
        "compile_evidence_budget_chars": 6000,
        "compile_max_sections": 12,
    },
    "demo-cpu": {
        # RE has one model slot (no separate code model the way EA does),
        # so demo-cpu and demo-gpu differ only in intent/documentation here,
        # not in value — both run the one 8B model. Kept as its own preset
        # rather than aliased to demo-gpu so a future per-slot RE model
        # split doesn't have to re-derive the CPU-safe choice from scratch.
        "num_ctx": 8192,
        "rag_context_budget_tokens": 2000,
        "model": "llama3.1:8b",
        "compile_evidence_budget_chars": 6000,
        "compile_max_sections": 12,
    },
}


class OllamaConfig(_YamlBacked):
    yaml_path: ClassVar[tuple[str, ...]] = ("llm", "ollama")
    base_url: str = "http://localhost:11434"
    model: str = "llama3.1:8b"
    temperature: float = 0.1
    # Resolved from the active model tier (see TIER_PRESETS /
    # resolve_llm_tier_config below) inside get_config() — not meant to be
    # set directly. Passed as the `num_ctx` Ollama option on every
    # generate/chat call (resource_explorer/llm_client.py).
    tier: str = DEFAULT_MODEL_TIER
    num_ctx: int = TIER_PRESETS[DEFAULT_MODEL_TIER]["num_ctx"]
    # Ceiling on generated tokens for the agent path (sent as Ollama's
    # `num_predict`). The hosted backends are capped at 4096 in llm_client.py;
    # without a cap here one degenerate answer held the shared Ollama for minutes.
    max_tokens: int = 4096


class OpenAIConfig(_YamlBacked):
    yaml_path: ClassVar[tuple[str, ...]] = ("llm", "openai")
    model: str = "gpt-4o-mini"
    temperature: float = 0.1


class AnthropicConfig(_YamlBacked):
    yaml_path: ClassVar[tuple[str, ...]] = ("llm", "anthropic")
    model: str = "claude-haiku-4-5-20251001"
    temperature: float = 0.1


class LLMConfig(_YamlBacked):
    yaml_path: ClassVar[tuple[str, ...]] = ("llm",)
    backend: str = "ollama"  # ollama | openai | anthropic
    ollama: OllamaConfig = Field(default_factory=OllamaConfig)
    openai: OpenAIConfig = Field(default_factory=OpenAIConfig)
    anthropic: AnthropicConfig = Field(default_factory=AnthropicConfig)


class EmbeddingsConfig(_YamlBacked):
    yaml_path: ClassVar[tuple[str, ...]] = ("embeddings",)
    model: str = "all-MiniLM-L6-v2"
    device: str = "auto"  # auto | mps | cuda | cpu
    dimension: int = 384


class RAGConfig(_YamlBacked):
    yaml_path: ClassVar[tuple[str, ...]] = ("rag",)
    top_k: int = 10
    min_score: float = 0.15
    max_collections_per_query: int = 3
    # Resolved from the active model tier inside get_config(). None (the
    # `dev` tier) means retrieved chunks are joined unchanged, as before
    # this feature existed; an int is a token budget (approximate — see
    # resource_explorer/prompt_templates.py's `_estimate_tokens`) that
    # build_context() truncates retrieved chunks to, highest-ranked first.
    budget_tokens: Optional[int] = None


class CacheConfig(_YamlBacked):
    yaml_path: ClassVar[tuple[str, ...]] = ("cache",)
    ttl_seconds: int = 3600
    max_size: int = 1000
    backend: str = "memory"  # memory | redis
    redis_url: str = ""


class GitHubConfig(_YamlBacked):
    yaml_path: ClassVar[tuple[str, ...]] = ("github",)
    token: str = Field(default="", alias="GITHUB_TOKEN")
    webhook_secret: str = Field(default="", alias="GITHUB_WEBHOOK_SECRET")
    requests_per_hour: int = 5000
    # The WHOLE zipball download, every attempt and back-off together (TR-62a). Also the clone's subprocess bound.
    clone_timeout_seconds: int = 300
    # TR-62a: every GitHub request waits at most this long for a connection read (PyGitHub's `timeout`, the
    # zipball's read timeout). The connect timeout is 10 s.
    request_timeout_seconds: int = 30
    # TR-62a: the longest a rate-limit or back-off wait may be. Longer fails the step NOW and names the reset time;
    # PyGitHub's default slept until the reset (up to an hour, hedwig 2026-11-18).
    rate_limit_max_wait_seconds: int = 60
    ssl_verify: bool = True  # set GITHUB__SSL_VERIFY=false in .env to bypass (insecure)
    # The single source for the GitHub API base URL (e.g. a GitHub Enterprise
    # install). There is no runtime override: discovery, surveys and ingestion
    # all resolve it through GitHubClient().
    base_url: str = Field(default="https://api.github.com", alias="GITHUB_BASE_URL")

    model_config = _ENV_FILE_CONFIG


class MLflowConfig(_YamlBacked):
    yaml_path: ClassVar[tuple[str, ...]] = ("observability", "mlflow")
    enabled: bool = True
    tracking_uri: str = "http://localhost:5025"
    experiment_name: str = "project-explorer"


class PhoenixConfig(_YamlBacked):
    yaml_path: ClassVar[tuple[str, ...]] = ("observability", "phoenix")
    enabled: bool = True
    collector_endpoint: str = "http://localhost:6006/v1/traces"
    #: Phoenix groups spans by project, and everything that does not name one
    #: lands in `default`. That is a shared bucket: measured 2026-09-09, this
    #: machine's Phoenix held 106 spans in `default` from an unrelated BeeAI
    #: tutorial run in December 2025 (OpenMeteoTool, DuckDuckGo, 7 errors), and
    #: RE's first real span landed among them — anyone opening Phoenix cold
    #: would reasonably read the tutorial's numbers as RE's. Naming the project
    #: separates them without deleting anyone's history.
    project_name: str = "resource-explorer"


class ObservabilityConfig(_YamlBacked):
    yaml_path: ClassVar[tuple[str, ...]] = ("observability",)
    mlflow: MLflowConfig = Field(default_factory=MLflowConfig)
    phoenix: PhoenixConfig = Field(default_factory=PhoenixConfig)
    #: Retained so an explicit sqlite:/// path still resolves, and because
    #: MetricsCollector's own constructor still honours it — but the default
    #: store is now the shared Postgres instance (2026-08-23), matching the
    #: registry and the feedback store. Override METRICS_DATABASE_URL for a
    #: from-scratch environment without the shared instance.
    metrics_db: str = "data/metrics.db"
    metrics_database_url: str = Field(
        # Empty: get_config() builds the shared-Postgres URL from PGVECTOR_* (TR-12). It used to carry the password.
        default="",
        alias="METRICS_DATABASE_URL",
    )


class AgentsConfig(_YamlBacked):
    yaml_path: ClassVar[tuple[str, ...]] = ("agents",)
    max_iterations: int = 20
    max_retries: int = 10
    stream_responses: bool = True
    # Bounds ConversationAgent._run_persistent's wait for one chat turn
    # (agent.run(), including every tool call it makes). Generous by
    # design — this is the backstop for a STUCK tool (a hung DB connect,
    # e.g.), not a latency budget for a normal slow LLM call. Added
    # 2026-09-13 after the :8810 incident: vector_search's Postgres
    # connect() never returned, and run_sync was waiting on it with no
    # timeout at all, freezing the event-loop thread that called it.
    chat_timeout_seconds: float = Field(default=300.0, alias="EXPLORER_CHAT_TIMEOUT_SECONDS")


class EgeriaConfig(BaseSettings):
    platform_url: str = Field(default="https://localhost:9443", alias="EGERIA_PLATFORM_URL")
    view_server: str = Field(default="qs-view-server", alias="EGERIA_VIEW_SERVER")
    engine_host: str = Field(default="engine-host", alias="EGERIA_ENGINE_HOST")
    #: What Egeria's platform container can see (Files step 2): host-prefix -> container-prefix pairs, as a JSON object
    #: or `host=container,host2=container2`. A pair set here wins over one read from `docker inspect` or the quickstart
    #: compose file. Empty by default: the map then starts from those two sources, or stays empty (never guessed).
    mount_map: str = Field(default="", alias="EGERIA_MOUNT_MAP")
    #: True: the map is EGERIA_MOUNT_MAP only. `docker inspect` is not run and the quickstart compose file is not read
    #: (for a host where RE must not call docker). False (the default): configured pairs are topped up from both.
    mount_map_only: bool = Field(default=False, alias="EGERIA_MOUNT_MAP_ONLY")
    #: The quickstart compose file whose `egeria-main` service lists the platform container's volumes (read only to
    #: pre-fill the map; relative host paths are resolved against the file's own directory). Empty: not read.
    quickstart_compose_file: str = Field(default="", alias="EGERIA_QUICKSTART_COMPOSE_FILE")
    #: The integration daemon a catalogue commit may ask to refresh the JDBC
    #: cataloguer (never to restart it). The scratch tests ran against this one.
    integration_daemon_server: str = Field(default="qs-integration-daemon", alias="EGERIA_INTEGRATION_DAEMON")
    #: The host names that all mean THIS machine, comma separated (D1-2, owner "Agree", 2026-10-30): a database's
    #: identity in Egeria is its endpoint (host, port, database), and an endpoint written under one of these names is
    #: the same endpoint under any other. Declared here only; `endpoint_identity.host_aliases` is its one reader.
    #: Configured, never guessed: a host not listed compares as itself.
    host_aliases: str = Field(default="localhost,127.0.0.1,host.docker.internal,laz", alias="EGERIA_HOST_ALIASES")
    #: RE's own service account, never a person (TR-37, owner decision 2026-11-17). NO default: a code default here
    #: was once a person's persona ("erinoverview"), so a missing id silently made RE act as that person. Unset
    #: means every path that needs the service account refuses (egeria_clients.NoServiceAccount).
    #: Named `RE_DAEMON_USER_ID` / `RE_DAEMON_USER_PASSWORD`, which is what the trellis compose already passes.
    #: The old names `EGERIA_USER_ID` / `EGERIA_USER_PASSWORD` are read for one release (removed after 6.3, see
    #: `LEGACY_DAEMON_ENV`): the new name wins when both are set, and `warn_daemon_env_once()` says so, by name only.
    #: Why not the old names: pyegeria's own fallback identity (settings.User_Profile) reads EGERIA_USER and
    #: EGERIA_USER_PASSWORD, so a service password kept under that name was one half of a silent fallback login.
    user_id: str = Field(default="", validation_alias=AliasChoices("RE_DAEMON_USER_ID", "EGERIA_USER_ID"))
    user_password: str = Field(default="", validation_alias=AliasChoices("RE_DAEMON_USER_PASSWORD", "EGERIA_USER_PASSWORD"))

    @model_validator(mode="after")
    def _new_daemon_names_win(self) -> "EgeriaConfig":
        """AliasChoices alone lets the old name win when it sits in a higher-priority SOURCE (the process
        environment outranks `.env`), so an old name in the environment would beat the new name in `.env`.
        The ruling is that the new name wins wherever it is: resolve it here, from the same sources."""
        for new, attr in (("RE_DAEMON_USER_ID", "user_id"), ("RE_DAEMON_USER_PASSWORD", "user_password")):
            value = _setting_value(new, dict(os.environ), _ENV_FILES)
            if value and getattr(self, attr) != value:
                setattr(self, attr, value)
        return self
    #: Further Egeria platforms a credential may be sent to, comma separated (Brief I). The
    #: configured `platform_url` is always allowed; any other URL is refused before a request.
    allowed_platform_urls: str = Field(default="", alias="EGERIA_ALLOWED_PLATFORM_URLS")
    #: Optional login-form prefill (`GET /api/auth/defaults`). Never the daemon's userId: the
    #: daemon (RE_DAEMON_USER_ID) is RE's service account, and the endpoint is public (Brief L).
    login_default_user: str = Field(default="", alias="RE_LOGIN_DEFAULT_USER")
    kafka_endpoint: str = Field(default="localhost:9092", alias="EGERIA_KAFKA_ENDPOINT")
    # Base URL for Egeria Workspaces' "The Catalog" app (egeria-workspaces-fs
    # PyegeriaWebHandler) — supports deep-linking to a specific element via
    # {portal_url}/tech-catalog?guid={guid}, which auto-resolves to the right
    # section (e.g. Surveys & Annotations for a SurveyReport guid). Confirmed
    # against egeria-workspaces-fs's Apache proxy config (fastapi-proxy.conf,
    # ServerName localhost:8885) — override if your deployment differs.
    portal_url: str = Field(default="http://localhost:8885", alias="EGERIA_PORTAL_URL")
    # Governance zones assigned by default when cataloging repos (survey) or databases
    # NOTE: nothing on the 2026-10-05 build assigns a default zone (the read-back found none on any element).
    # A catalogue commit for a database writes a ZoneMembership ONLY when this (or the
    # EXPLORER_PUBLISH_ZONES environment variable) is set, and then as its LAST write. UNVERIFIED
    # FOR A SECOND COMMIT: a zone on the database element may lock the service identity, the
    # survey engine and the cataloguer out of later anchored writes. First live use: a throwaway
    # database with TWO commits, the second exercising anchored writes under the zone.
    default_catalog_zones: NameList = Field(default_factory=list)
    default_survey_zones: NameList = Field(default_factory=list)
    # Secrets store used when Egeria's own native "catalog and survey" processes
    # need credentials. Confirmed live 2026-07-09: secrets are written via
    # AutomatedCuration.save_client_side_secret(secrets_store_guid, body) with
    # secret key names "userId"/"clearPassword" for Postgres resources — but
    # this was never wired into a caller until PROBES-2026-09-21.md's investigation (2026-09-21)
    # found the reason a
    # freshly-cataloged coco_pharma asset still failed its native survey with
    # a SCRAM/no-password error: its embedded SecretsStoreConnection carried
    # the literal unsubstituted template placeholders "~{secretsCollectionName}~"
    # / "~{secretsStorePathName}~" — nothing had ever supplied real values for
    # either. **Decision (project owner, 2026-09-21):** Egeria does not share
    # secrets across clients — RE must keep its own secrets store (a YAML file
    # via Egeria's own client-side-secret structure, see
    # https://egeria-project.org/concepts/client-side-secret) rather than
    # pointing at Egeria's bundled egeria-servers.omsecrets/integration
    # .omsecrets/coco-user-directory.omsecrets, none of which are ever named
    # for a database RE surveys. secrets_store_guid is left blank by default —
    # EgeriaDatabaseSurveyor._ensure_own_secrets_store_guid() finds-or-creates
    # RE's own SecretsStore Connection/Endpoint/ConnectorType graph on first
    # use (same find-by-qualifiedName-then-create idiom as
    # _create_postgres_element_from_template) and caches the guid — set this
    # explicitly only to point at a pre-existing one instead. The path name
    # default now points at RE's own file rather than reusing one of Egeria's,
    # under the same bind-mounted directory (/deployments/secrets) every
    # deployment profile already gives the engine host container.
    secrets_store_guid: str = Field(default="", alias="EGERIA_SECRETS_STORE_GUID")
    secrets_store_path_name: str = Field(
        default="/deployments/secrets/resource-explorer.omsecrets",
        alias="EGERIA_SECRETS_STORE_PATH_NAME",
    )
    # The SAME physical .omsecrets file as secrets_store_path_name above, but
    # named from RE's own (bare-host) filesystem rather than from inside the
    # engine host container. secrets_store_path_name is a value RE hands to
    # Egeria (SecretsStorePathName, resolved container-side, e.g.
    # /deployments/secrets/resource-explorer.omsecrets) — RE itself is not on
    # that filesystem and cannot open that path directly. This is the bind
    # mount's host-side path (e.g. .../runtime-volumes/quickstart-platform-
    # data/secrets/resource-explorer.omsecrets) that lets RE read/write the
    # file directly for the credential-storage/drift-detection work in
    # docs/design-notes/exchange/REPLY-DATABASE-CREDENTIAL-CAPABILITY-VISIBILITY.md
    # §7 ("one secrets-collection name per (resource, role), written to both
    # places by RE in the same operation"). Empty by default — most
    # deployments (CI, a from-scratch checkout, a remote engine host) have no
    # host-visible path to this file at all, and every caller of
    # omsecrets_store must treat that as a plain no-op, never an error.
    secrets_store_local_path: str = Field(
        default="", alias="EGERIA_SECRETS_STORE_LOCAL_PATH"
    )

    model_config = _ENV_FILE_CONFIG


class KrokiConfig(BaseSettings):
    """Self-hosted diagram-rendering service (mermaid, among others) —
    backs POST /api/diagrams/mermaid, which the frontend calls instead of
    rendering mermaid client-side. Same shared container the rest of the
    egeria-v6 checkout uses (egeria-shared-kroki, defined in
    egeria-workspaces-fs/compose-configs/shared-infra/shared-infra.yaml),
    reached via its published host port — resource-explorer runs as a bare
    `uv run` process, not on the egeria_network docker network, so it can't
    resolve the container by name (http://egeria-shared-kroki:8000, the URL
    other *containerized* Egeria services use) the way they can.

    The default assumes Kroki runs on the same host as resource-explorer
    (a single-box dev checkout). In a deployment where Egeria/Kroki run on a
    different host, override KROKI_URL to that host's published Kroki port
    — nothing else needs to change; diagrams.py never assumes localhost.
    See docs/kroki-diagram-rendering.md for the full picture, including why
    this is deliberately a backend proxy rather than the browser calling
    Kroki directly, and what happens when Kroki is unreachable (a real
    concern once it's on a different host — network hiccups become more
    likely, not just "container isn't running").

    Published host port is 6002, not Kroki's own default 8000 — shared-infra.yaml
    moved off 8000 because it collided with common local dev servers (e.g.
    `mkdocs serve`) on the same host. Container-internal port is still 8000
    (unaffected; that's what the container-to-container URL above uses).
    """
    url: str = Field(default="http://localhost:6002", alias="KROKI_URL")
    # Higher than diagrams.py's old flat 15s default — a remote Kroki adds
    # real network latency on top of render time, which local-only testing
    # can't surface. Tune down for a known-fast local setup if 30s ever
    # feels too patient for a hung request.
    timeout_seconds: float = Field(default=30.0, alias="KROKI_TIMEOUT_SECONDS")

    model_config = _ENV_FILE_CONFIG


#: Default ceiling (seconds) on waiting for ONE Prefect-dispatched step's flow
#: run to reach a terminal state. 1200 s = 20 min. Basis: the slowest measured
#: Prefect-eligible step, assessment/secret_scan (repo_secret_scan), has median
#: 330.8 s (n=1) in docs/funnel-cost-measured.md (the PR/CI session's own
#: measurement quoted 277 s / median 331 s), declared compute_cost "minutes";
#: 1200 s is ~3.6x that median — generous for a slow repo, yet bounded.
DEFAULT_PREFECT_STEP_TIMEOUT_SECONDS = 1200.0


class PrefectConfig(BaseSettings):
    api_url: str = Field(default="http://localhost:4200/api", alias="PREFECT_API_URL")
    ui_url: str = Field(default="http://localhost:4200", alias="PREFECT_UI_URL")
    # True as of 2026-09-19 (project owner decision, PLAN-PREFECT-OR-ALTERNATIVE.md
    # §5 phase 3) — the gate for this default ("once phase 2 passes") is
    # satisfied: a live end-to-end repo_arch_coupling run through Prefect
    # completed cleanly, with a real result via state.result() and no silent
    # duplicate local execution (see PLAN-PREFECT-OR-ALTERNATIVE.md §5a).
    #
    # Was False 2026-09-04 – 2026-09-19 (and briefly True 2026-08-26 –
    # 2026-09-04, before the root cause below was understood). That earlier
    # True default leaked: 13 orphaned `prefect.server.api.server:create_app`
    # subprocess servers were found on this machine, reparented to launchd,
    # days old. Cause was NOT run_prefect_step's own fallback (that path is
    # fine — an unreachable PREFECT_API_URL falls back to running the step
    # locally in-process). It was Prefect's *own* client: when enabled=True
    # and no reachable API is configured, `prefect.client.get_client()`
    # itself starts an ephemeral subprocess server rather than raising —
    # and nothing in RE ever shuts that subprocess down, so every process
    # that ever dispatched a `prefect step` with Prefect enabled and no real
    # server up left one behind. Fixed at the root (prefect_adapter.py forces
    # `PREFECT_SERVER_EPHEMERAL_ENABLED=false` in-process, independent of
    # this default) before this default was flipped back on — the earlier
    # incident was a reason to fix the leak, not a permanent reason to leave
    # Prefect off.
    #
    # This default assumes a deployment where a compose service actually
    # provides Prefect — egeria-workspaces' optional-associated-runtimes/
    # prefect, or an equivalent — is reachable at PREFECT_API_URL. Without
    # one, `run_prefect_step` still degrades to running the step locally
    # (see the fallback branch's own comment), so a checkout with no Prefect
    # server at all keeps working, just without Prefect's retries/telemetry.
    # Steps that don't declare executes_at: prefect are unaffected regardless
    # of this setting (see route_local_steps).
    enabled: bool = Field(default=True, alias="PREFECT_ENABLED")
    work_pool: str = Field(default="resource-explorer-pool", alias="PREFECT_WORK_POOL")   # TR-45: the bundled workers' pool
    # Deadline for a dispatched step's flow run (seconds); see
    # DEFAULT_PREFECT_STEP_TIMEOUT_SECONDS for the basis of the default.
    step_timeout_seconds: float = Field(
        default=DEFAULT_PREFECT_STEP_TIMEOUT_SECONDS, gt=0,
        alias="PREFECT_STEP_TIMEOUT_SECONDS")
    # Route steps that explicitly declare executes_at="resource-explorer" through
    # Prefect as well. Off by default, and deliberately its own setting rather
    # than a second meaning for `enabled`.
    #
    # `enabled` used to imply this, so turning Prefect on silently overrode every
    # definition that had named its engine. executes_at is documented as naming
    # the execution engine and as being open-ended precisely so engines can be
    # chosen per step (docs/Backlog.md) — a global flag that overrules it takes
    # away the only way to say "run this one here", and makes executes_at:
    # "prefect" redundant into the bargain.
    #
    # Wanting RE's own steps run through Prefect for retries and telemetry is a
    # legitimate deployment choice; it just has to be asked for.
    #
    # DEPRECATED (TR-11 F-AB-3, 2026-11-17): `true` is an alias for PREFECT_DISPATCH_STEPS=all. Read through
    # surveyors/step_dispatch_policy.resolve, never on its own; PREFECT_DISPATCH_STEPS wins when both are set.
    route_local_steps: bool = Field(default=False, alias="PREFECT_ROUTE_LOCAL_STEPS")
    # Which of Resource Explorer's own (executes_at: resource-explorer) steps go to a Prefect worker, per step:
    # a comma list of step keys and/or the tokens `heavy` (StepInfo.compute_cost in
    # step_dispatch_policy.HEAVY_COMPUTE) and `all`. "" (default) dispatches none of them. Each dispatched step
    # costs ~15 s of hand-off (TR-11 A/B, 2026-11-17), so list only steps heavy enough to move off RE's process.
    # Decided in one place, step_dispatch_policy.dispatch_decision; validated and logged at startup.
    dispatch_steps: str = Field(default="", alias="PREFECT_DISPATCH_STEPS")
    # A pool worker with no Prefect `status` of its own counts as live when its last heartbeat is within
    # this many heartbeat intervals (the worker's own `heartbeat_interval_seconds`, else 30 s). Read by
    # bootstrap.check_prefect_pool_workers, which counts live workers rather than registrations.
    worker_live_factor: float = Field(default=3.0, gt=0, alias="PREFECT_WORKER_LIVE_FACTOR")

    model_config = _ENV_FILE_CONFIG


class RegistryConfig(BaseSettings):
    """Registry storage location. Defaults to the same shared Postgres
    instance/database Egeria Advisor uses (see PgVectorConfig) — search_path
    pinned to `resource_explorer` via the connection URL's `options` query
    param (`-csearch_path=resource_explorer`), so registry.py's ~27
    CREATE TABLE/INSERT/SELECT statements stay schema-agnostic; no
    per-statement schema-qualification needed. Override REGISTRY_DATABASE_URL
    directly (e.g. back to sqlite:///data/registry.db) for a from-scratch
    environment without the shared instance.
    """
    database_url: str = Field(
        # Empty: get_config() builds the shared-Postgres URL from PGVECTOR_* (TR-12). It used to carry the password.
        default="",
        alias="REGISTRY_DATABASE_URL",
    )

    model_config = _ENV_FILE_CONFIG


class WebUIConfig(BaseSettings):
    """Web UI settings. `/` and `/next` both serve the one UI."""
    #: The URL a browser elsewhere uses to reach this RE web app (e.g. `http://<box-hostname>:8810`), the same
    #: value the Portal's tile uses (EGERIA_RESOURCE_EXPLORER_URL). Read by a work list's publish to write
    #: `additionalProperties.resourceExplorerUrl` on its WorkingSet, so the Portal can link back. Empty (the
    #: default): no link is written. There is deliberately no localhost default: a reader on another machine
    #: following it would reach its own localhost.
    public_url: str = Field(default="", alias="RE_PUBLIC_URL")

    model_config = _ENV_FILE_CONFIG


class FeedbackConfig(BaseSettings):
    """Product/UI feedback storage + minimal admin gating.

    Kept apart from the project/resource registry, since feedback is an
    operationally distinct support/triage workflow. Since 2026-11-09 the rows
    live in the shared trellis-feedback tables, on this URL's search_path —
    see resource_explorer/feedback_store.py.

    admin_token / admin_users are NOT a general auth system — see
    resource_explorer/web/admin_auth.py. Leaving both unset means every
    admin-only endpoint denies all requests (fail closed), unless
    RE_ADMIN_OPEN_WHEN_UNCONFIGURED is set for local dev.
    """
    #: Defaults to the same shared Postgres instance/schema the registry uses
    #: (2026-08-23), not a local SQLite file. This store was written to be
    #: portable from the start — it uses ProjectRegistry's ConnectionWrapper and
    #: a SQLAlchemy engine, and its own docstring says "nothing here is
    #: SQLite-specific" — so only the default URL was still pointing at a file.
    #: Override FEEDBACK_DATABASE_URL (e.g. back to sqlite:///data/feedback.db)
    #: for a from-scratch environment without the shared instance.
    database_url: str = Field(
        # Empty: get_config() builds the shared-Postgres URL from PGVECTOR_* (TR-12). It used to carry the password.
        default="",
        alias="FEEDBACK_DATABASE_URL",
    )
    admin_users: NameList = Field(default_factory=list, alias="FEEDBACK_ADMIN_USERS")
    admin_token: str = Field(default="", alias="FEEDBACK_ADMIN_TOKEN")
    #: Local dev only (owner ruling 2026-10-14). With no admin configured, `require_admin` refuses everyone; this
    #: brings back "any signed-in user may act" for Retry / Run bootstrap / bulk resolve. Ignored once an admin
    #: is configured; never admits an anonymous caller; never affects `is_admin_request` (Feedback, Curate).
    admin_open_when_unconfigured: bool = Field(default=False, alias="RE_ADMIN_OPEN_WHEN_UNCONFIGURED")

    model_config = _ENV_FILE_CONFIG


class ArtifactTreeSettings(BaseSettings):
    """Containment trees over ingested artifacts (trellis-artifact-tree).

    OFF BY DEFAULT, and off means byte-for-byte today's behaviour: no tree is
    built, no connection is opened, no table is created. On means trees are
    built and persisted IN ADDITION to the existing chunking — not instead of
    it. Chunks are retrieval units sized by content profile; tree nodes are
    containment units that compression rungs are cut from. Replacing one with
    the other is the conflation docs/context-compilation-design.md §15 exists
    to prevent, so both are produced from the same walk.

    Connection details are deliberately NOT separate env vars: the tree lives
    in the same Postgres as pgvector (that being the reason pgvector was chosen
    over a standalone vector store — structure and vectors join in one query).
    Only the schema is its own, because both RE and EA write trees and the
    tables therefore belong to neither app's schema.
    """
    enabled: bool = Field(default=False, alias="ARTIFACT_TREE_ENABLED")
    schema_name: str = Field(default="artifact_tree", alias="ARTIFACT_TREE_SCHEMA")
    # OCR for PDFs. Off by default because Docling's DEFAULT engine is broken
    # here (rapidocr needs omegaconf, which soda-core's antlr4 pin holds at
    # 2.0.6, which rejects rapidocr's own PosixPath) -- with it on, EVERY
    # conversion fails. Not because OCR is unwanted: tables and headings
    # extract without it, but text inside a scanned page or a diagram does not.
    # Turning it on needs a different engine, not the soda migration:
    #   pip install 'trellis-artifact-tree[ocr]'      -> easyocr, portable
    #   pip install 'trellis-artifact-tree[ocr-mac]'  -> ocrmac, macOS, lighter
    pdf_ocr: bool = Field(default=False, alias="PDF_OCR_ENABLED")
    pdf_ocr_engine: str = Field(default="easyocr", alias="PDF_OCR_ENGINE")

    model_config = _ENV_FILE_CONFIG


class RunsConfig(BaseSettings):
    """Freshness gating for USER-INITIATED analysis runs."""

    #: How recently an analysis's data must have been produced for a new run to
    #: be considered redundant. Measured 2026-09-10 over 1,207 successful runs:
    #: 20.7% happened within 5 minutes of an identical prior run, and ~95% of
    #: those produced no different findings — a fifth of all runs buying
    #: nothing, at up to 110s each. The 1h→6h step is only +1.4pp, a flat
    #: region between burst duplication and the legitimate daily cadence, so
    #: anywhere in it behaves much the same; 1 hour sits at its start.
    #:
    #: Per-tier thresholds are the better answer and are NOT possible yet: they
    #: need the rot measurement in the funnel-cost spec's §5, which needs
    #: material-difference detection that does not exist. One number, honestly
    #: a placeholder, beats a per-tier table invented from nothing.
    freshness_seconds: int = 3600
    #: Gate user-initiated runs only. The scheduler is deliberately exempt (a
    #: project-owner decision, 2026-09-10): skipping scheduled sweeps would
    #: change what "nightly" means, which is a different decision from sparing
    #: someone a redundant click.
    gate_user_runs: bool = True
    #: Whether a run's auto-publish drains the Egeria outbox inline, before the
    #: run returns (True), or only enqueues the outbox rows and leaves draining
    #: to the scheduler's periodic `_drain_egeria_outbox` cycle (False, the
    #: default since 2026-10-14). Both paths enqueue the run's annotations, its
    #: evidence links (keyed by row id until their referents land) and one
    #: `publish_read_back` row; the run's publish word is derived from those
    #: rows (`registry.publish_proofs`): "queued for publish", "published ·
    #: read back", or "publish failed" with Egeria's words.
    #:
    #: Project-owner decision, 2026-10-14: a synchronous survey or analysis
    #: does NOT wait for its publish. Measured 2026-09-13 on a real
    #: `language_file_classification` publish (`egeria_workspaces_git`, 53
    #: outbox rows): the inline drain cost 546.61s of the run's 558.89s total.
    #: `RUNS_PUBLISH_INLINE=true` keeps the old wait; the per-run "wait" choice
    #: still overrides either way. The engine host is not governed by this
    #: flag: its publisher takes no `defer_drain` and completes in its own
    #: handler, because finishing an engine action needs the report GUID.
    publish_inline: bool = Field(default=False, alias="RUNS_PUBLISH_INLINE")


class SamplingSettings(BaseSettings):
    """Sampling settings for the value-sampling steps (design §5.8: global → per resource type → per resource
    → per run, narrowest wins; `surveyors/database/sampling.resolve_sampling_config`).

    The two deployment-wide scopes live here, each a JSON object of SamplingConfig fields (`strategy`,
    `max_rows`, `max_bytes`, `max_values`, `seed`, `time_budget`, `strata_column`):

        SAMPLING_DEFAULTS='{"strategy": "head", "max_rows": 5000}'
        SAMPLING_BY_RESOURCE_TYPE='{"database": {"time_budget": 30}}'

    The per-resource scope is a registry row (`ProjectRegistry.set_resource_sampling`), and the per-run scope
    is a step's `sampling` request parameter. Stored as text and parsed defensively, like `parse_str_list`: a
    value that is not a JSON object logs one warning and is treated as unset, so a typo never stops the process
    (a list setting once crashed the web process at startup, 2026-10-14). A JSON object with a bad field is
    refused later, by `resolve_sampling_config`, when a step uses it: the step reports the error rather than
    sampling with something nobody configured.
    """

    defaults_json: str = Field(default="", alias="SAMPLING_DEFAULTS")
    by_resource_type_json: str = Field(default="", alias="SAMPLING_BY_RESOURCE_TYPE")

    model_config = _ENV_FILE_CONFIG

    @staticmethod
    def _object(text: str, setting: str) -> dict:
        if not (text or "").strip():
            return {}
        try:
            value = json.loads(text)
        except ValueError:
            value = None
        if not isinstance(value, dict):
            logging.getLogger(__name__).warning("%s is not a JSON object; ignored", setting)
            return {}
        return value

    def defaults(self) -> dict:
        """The global scope's overrides ({} when unset or unreadable)."""
        return self._object(self.defaults_json, "SAMPLING_DEFAULTS")

    def for_resource_type(self, resource_type: str) -> dict:
        """The overrides for one resource type ({} when unset, unreadable, or not an object)."""
        value = self._object(self.by_resource_type_json, "SAMPLING_BY_RESOURCE_TYPE").get(resource_type)
        return value if isinstance(value, dict) else {}


class ValueProfileSettings(BaseSettings):
    """Bounds for the whole-table value profile (`postgres_value_profile`; DESIGN-VALUE-PROFILE-AND-QUALITY-CHECKS.md
    §4) and for `run_quality_checks`. Slice 1 never samples: a table is profiled whole, or not at all, and there is
    NO size cap (owner, DESIGN-QUALITY-AT-SCALE-AND-TESTGEN.md 2.3).

    `table_budget_seconds`: the one bound on a table's profile, the total time across its chunks (owner, 2026-10-21:
    5 minutes per table). Each chunk's statement timeout is what is left of it, so a chunk may take any time inside
    the budget; past it the table is `not_measured` as "profile incomplete", never partly counted.
    `statement_timeout_seconds`: the `SET LOCAL statement_timeout` of each QUALITY CHECK statement (`run_checks`); a
    timeout is an `error` result with Postgres's words. The profile does not read it.
    `live_write_table_share`: when a repeat publish finds counts moved on MORE than this share of the tables it
    measured, the run card adds "this database is written live · see change rates" (architect ruling 5,
    2026-10-24; `profile_publish.written_live`). A share from 0 to 1."""

    statement_timeout_seconds: int = Field(default=60, alias="VALUE_PROFILE_STATEMENT_TIMEOUT_SECONDS")
    table_budget_seconds: int = Field(default=300, alias="VALUE_PROFILE_TABLE_BUDGET_SECONDS")
    live_write_table_share: float = Field(default=0.25, ge=0, le=1, alias="VALUE_PROFILE_LIVE_WRITE_TABLE_SHARE")
    #: Port step 8 (DESIGN-QUALITY-STEP-8-HASHES-AND-FREQUENT-VALUES.md): take each column's value hashes and the date epoch sum, and infer a key
    #: per table for the keyed hash. Off by default, as TestGen's table comparison is; whole-table reads, each under
    #: `hash_budget_seconds` (5 minutes) of its own.
    value_hashes: bool = Field(default=False, alias="VALUE_PROFILE_HASHES")

    model_config = _ENV_FILE_CONFIG


class QualityChecksSettings(BaseSettings):
    """What a proposed quality check starts with (design §4). A person can change any single check's threshold
    before accepting it; these decide only the proposal.

    `row_ct_pct_default_threshold`: Row_Ct_Pct (row count within N percent of the baseline) is the one check
    Resource Explorer proposes on its own initiative (the vendored catalogue has no default for it), so its
    threshold is Resource Explorer's: 10 percent unless set."""

    row_ct_pct_default_threshold: float = Field(default=10, alias="QUALITY_CHECKS_ROW_CT_PCT_DEFAULT_THRESHOLD")

    model_config = _ENV_FILE_CONFIG


class StartSettings(BaseSettings):
    """The Start page's limits, and the catalogue scope's dormancy (project owner's decision, 2026-12-08: "the parameter
    should be externalized with other parameters"). Each is set by its environment name; the defaults are written
    here, not in `configdata/explorer.yaml` (project owner's decision, 2026-12-08: "Move start: to config.py"). An
    admin store for them comes later.

    `stale_*_days`: a card is stale when its last survey, or its last import, is older than this many days, per
    kind. 30 each by default. A survey of open data is not run yet; its limit is here so the setting exists before it is.
    `dormancy_days`: the catalogue scope's dormancy threshold (`catalogue_scope.activity_for`): zero writes counted
    over at least this many days of cumulative-counter evidence. 90 by default (designer round 2, 2026-10-05)."""

    stale_survey_repo_days: int = Field(default=30, ge=1, alias="START_STALE_DAYS_SURVEY_REPO")
    stale_survey_db_days: int = Field(default=30, ge=1, alias="START_STALE_DAYS_SURVEY_DB")
    stale_survey_filesystem_days: int = Field(default=30, ge=1, alias="START_STALE_DAYS_SURVEY_FILESYSTEM")
    stale_survey_open_data_days: int = Field(default=30, ge=1, alias="START_STALE_DAYS_SURVEY_OPEN_DATA")
    stale_import_open_data_days: int = Field(default=30, ge=1, alias="START_STALE_DAYS_IMPORT_OPEN_DATA")
    dormancy_days: int = Field(default=90, ge=1, alias="DORMANCY_DAYS")

    model_config = _ENV_FILE_CONFIG

    def stale_days(self, fact: str, kind: str) -> int | None:
        """The limit for `fact` ("survey" or "import") of a `kind` (the UI's kind word), None when it has none."""
        return getattr(self, f"stale_{fact}_{kind}_days", None)


class LayoutSettings(BaseSettings):
    """Layout profiles (F1; RE layout L1). Project owner's decision, 2026-12-09: "One dir per RE install now but goal will be
    to move to Egeria later, keeping the local dir too".

    `profiles_dir` (`LAYOUT_PROFILES_DIR`): ONE folder of this install's own layout profiles, one `<id>.yaml` each. They are
    listed beside the shipped profiles, marked as the owner's own, and the fs_layout_conformance step can run them. Empty
    (the default): the shipped profiles only. A leading `~` is expanded here, once. A profile whose id is also shipped, or
    that does not load, is listed with its reason and cannot be chosen."""

    profiles_dir: str = Field(default="", alias="LAYOUT_PROFILES_DIR")
    #: RE layout L4 (Step 0 Amendments 2-3, project owner's decisions of 2026-12-10): the Egeria zones a layout made
    #: from one of this install's own profiles is created in, comma-separated. Empty (the default): NO zones, an
    #: explicit empty list, so every active user can read it. Never "public": a zone with no security control grants
    #: no one. Each zone named must have a control that grants reading; a publish into one that has none is refused.
    #: Shipped and trellis profiles always get no zones.
    profiles_zones: str = Field(default="", alias="LAYOUT_PROFILES_ZONES")

    model_config = _ENV_FILE_CONFIG

    def profiles_zone_list(self) -> list[str]:
        return [z.strip() for z in (self.profiles_zones or "").split(",") if z.strip()]

    @field_validator("profiles_dir")
    @classmethod
    def _expand_home(cls, v: str) -> str:
        v = (v or "").strip()
        return os.path.expanduser(v) if v else ""


class RuntimeConfig(BaseSettings):
    """Process-role runtime settings — see docs/process-model.md and
    docs/runtime-architecture-plan.md §2.

    sync_pool_size bounds the ONE shared thread pool per process that
    bridges sync pyegeria/BeeAI calls into async code
    (resource_explorer/concurrency.py). It replaced six ad hoc pools, one
    of which was constructed with no max_workers at all. 8 matches the
    old per-batch ceiling (_GUID_RESOLVE_WORKERS in
    surveyors/survey_definition_reader.py) — these are reads against one
    Egeria server, and the goal is to stop waiting in series, not to
    load-test someone else's platform.

    embed_worker decides whether the FastAPI lifespan runs the worker
    role in-process (background loops in a daemon thread). It defaults
    True so `make dev` and an existing .env keep behaving exactly as
    they did when the loops were started from the lifespan directly.
    `resource-explorer web --no-embed-worker` sets it to False for this
    process; leader election (resource_explorer/leader_election.py) is
    what makes it safe to leave on with --workers N.
    """
    sync_pool_size: int = Field(default=8, alias="EXPLORER_SYNC_POOL_SIZE")
    embed_worker: bool = Field(default=True, alias="EXPLORER_EMBED_WORKER")

    model_config = _ENV_FILE_CONFIG


class ResolvedLLMTierConfig(BaseModel):
    """The effective Ollama model, num_ctx, and RAG context budget after
    resolving the active tier against any explicit override. See
    TIER_PRESETS above and resolve_llm_tier_config()'s docstring."""
    tier: str
    model: str
    num_ctx: int
    rag_context_budget_tokens: Optional[int]
    compile_evidence_budget_chars: int = 6000
    compile_max_sections: int = 12


def resolve_model_tier() -> str:
    """
    Resolve the active model tier.

    Priority: ``EXPLORER_MODEL_TIER`` env var, then the ``dev`` default. An
    unrecognised value is logged and skipped rather than raised, so a typo
    degrades to the default instead of failing startup.

    (configdata/explorer.yaml is read at runtime for its sections, but it has
    no ``llm.tier`` key, so there is no yaml fallback to check here; the env
    var and the default are the only two sources.)
    """
    env_tier = os.environ.get("EXPLORER_MODEL_TIER", "").strip()
    if env_tier:
        if env_tier in TIER_PRESETS:
            return env_tier
        log.warning(
            "Unknown EXPLORER_MODEL_TIER=%r (expected one of %s); falling back to default",
            env_tier, sorted(TIER_PRESETS),
        )
    return DEFAULT_MODEL_TIER


def _int_override(env_name: str, preset_value: int, *, minimum: int) -> int:
    """The env override if set to an integer >= `minimum`, else the preset value.
    An unusable value is logged and skipped, like an unknown tier: a typo must not fail startup."""
    raw = os.environ.get(env_name, "").strip()
    if raw:
        try:
            value = int(raw)
        except ValueError:
            value = None
        if value is not None and value >= minimum:
            return value
        log.warning("Ignoring %s=%r (expected an integer >= %d); using the tier's %d",
                    env_name, raw, minimum, preset_value)
    return preset_value


def resolve_llm_tier_config() -> ResolvedLLMTierConfig:
    """
    Resolve the effective Ollama model, ``num_ctx``, and RAG context budget
    for the active tier.

    Model resolution order (highest wins):
      1. ``LLM__OLLAMA__MODEL`` env var, if actually present in the
         environment (checked via ``os.environ`` directly, not the
         pydantic-resolved value, so an unset var never masquerades as an
         override — matches egeria-advisor's OLLAMA_MODEL precedence
         check in resolve_llm_tier_config()).
      2. The resolved tier's preset model.
      3. ``OllamaConfig``'s own class default (only reachable for ``dev``,
         whose preset leaves the model alone).

    The compile limits follow the same order: ``EXPLORER_COMPILE_EVIDENCE_BUDGET_CHARS``
    (>= 1) and ``EXPLORER_COMPILE_MAX_SECTIONS`` (>= 0; 0 is no cap), then the tier's preset.
    """
    tier = resolve_model_tier()
    preset = TIER_PRESETS[tier]

    explicit_model = os.environ.get("LLM__OLLAMA__MODEL", "").strip()
    if explicit_model:
        model = explicit_model
    elif preset["model"]:
        model = preset["model"]
    else:
        model = OllamaConfig.model_fields["model"].default

    return ResolvedLLMTierConfig(
        tier=tier,
        model=model,
        num_ctx=preset["num_ctx"],
        rag_context_budget_tokens=preset["rag_context_budget_tokens"],
        compile_evidence_budget_chars=_int_override(
            "EXPLORER_COMPILE_EVIDENCE_BUDGET_CHARS", preset["compile_evidence_budget_chars"], minimum=1),
        compile_max_sections=_int_override(
            "EXPLORER_COMPILE_MAX_SECTIONS", preset["compile_max_sections"], minimum=0),
    )


_llm_tier_config: ResolvedLLMTierConfig | None = None


class PublicUrlInvalid(ValueError):
    """`RE_PUBLIC_URL` is set and is not an http(s) URL; RE refuses to start with it."""


def check_public_url(raw: str | None = None) -> str:
    """`RE_PUBLIC_URL` as a checked URL, or `PublicUrlInvalid` quoting the value. Empty is fine (no link back is
    written). Set, it must be an http(s) URL with a host and no whitespace anywhere in it: a value run into
    the next line of a `.env` (`http://localhost:8813git push origin ...`, found live 2026-10-21) otherwise
    becomes a link that Portal readers follow into the void, so RE refuses to start rather than warn and carry on.
    Returns the value without surrounding whitespace."""
    from urllib.parse import urlsplit

    value = WebUIConfig().public_url if raw is None else raw
    value = value or ""
    if not value.strip():
        return ""
    text = value.strip()
    problem = ""
    if any(c.isspace() for c in text):
        problem = "it contains whitespace"
    else:
        try:
            parts = urlsplit(text)
            if parts.scheme not in ("http", "https") or not parts.hostname:
                problem = "it is not an http:// or https:// URL with a host"
            else:
                parts.port  # noqa: B018 -- raises ValueError for a port that is not a number in range
        except ValueError:
            problem = "its port is not a number"
    if problem:
        raise PublicUrlInvalid(
            f"RE_PUBLIC_URL={value!r} is not a usable URL ({problem}). Set it to the address a browser elsewhere uses "
            "to reach this web app, such as http://box-hostname:8810, or leave it empty; Resource Explorer will not "
            "start with it as it is.")
    return text


def get_llm_tier_config(force_refresh: bool = False) -> ResolvedLLMTierConfig:
    """Return the cached resolved tier config, logging it once on first
    resolution. That first resolution usually happens before logging is
    configured (the CLI's get_config() runs first), so the lazy line is lost;
    a start-up line must come from log_llm_tier_config()."""
    global _llm_tier_config
    if _llm_tier_config is None or force_refresh:
        _llm_tier_config = resolve_llm_tier_config()
        _log_llm_tier_config(_llm_tier_config)
    return _llm_tier_config


def log_llm_tier_config() -> ResolvedLLMTierConfig:
    """Log the resolved tier config now, cached or not. For start-up (web/app.py's
    lifespan), where get_llm_tier_config() is a no-op because something resolved
    it before logging was set up."""
    cfg = get_llm_tier_config()
    _log_llm_tier_config(cfg)
    return cfg


def _log_llm_tier_config(cfg: ResolvedLLMTierConfig) -> None:
    log.info(
        "LLM tier resolved: tier=%s model=%s num_ctx=%s rag_context_budget_tokens=%s "
        "compile_evidence_budget_chars=%s compile_max_sections=%s",
        cfg.tier, cfg.model, cfg.num_ctx, cfg.rag_context_budget_tokens,
        cfg.compile_evidence_budget_chars, cfg.compile_max_sections,
    )


class ExplorerConfig(BaseSettings):
    pgvector: PgVectorConfig = Field(default_factory=PgVectorConfig)
    llm: LLMConfig = Field(default_factory=LLMConfig)
    embeddings: EmbeddingsConfig = Field(default_factory=EmbeddingsConfig)
    rag: RAGConfig = Field(default_factory=RAGConfig)
    cache: CacheConfig = Field(default_factory=CacheConfig)
    github: GitHubConfig = Field(default_factory=GitHubConfig)
    observability: ObservabilityConfig = Field(default_factory=ObservabilityConfig)
    agents: AgentsConfig = Field(default_factory=AgentsConfig)
    egeria: EgeriaConfig = Field(default_factory=EgeriaConfig)
    kroki: KrokiConfig = Field(default_factory=KrokiConfig)
    prefect: PrefectConfig = Field(default_factory=PrefectConfig)
    registry: RegistryConfig = Field(default_factory=RegistryConfig)
    feedback: FeedbackConfig = Field(default_factory=FeedbackConfig)
    artifact_tree: ArtifactTreeSettings = Field(default_factory=ArtifactTreeSettings)
    runtime: RuntimeConfig = Field(default_factory=RuntimeConfig)
    runs: RunsConfig = Field(default_factory=RunsConfig)
    sampling: SamplingSettings = Field(default_factory=SamplingSettings)
    value_profile: ValueProfileSettings = Field(default_factory=ValueProfileSettings)
    quality_checks: QualityChecksSettings = Field(default_factory=QualityChecksSettings)
    start: StartSettings = Field(default_factory=StartSettings)
    layout: LayoutSettings = Field(default_factory=LayoutSettings)

    model_config = SettingsConfigDict(
        env_file=_ENV_FILES,
        env_file_encoding="utf-8",
        env_nested_delimiter="__",
        extra="ignore",
    )


_config: ExplorerConfig | None = None


def egeria_platform_url() -> str:
    """THE Egeria platform URL (Brief I round 4, found live on 8813): `config.egeria.platform_url`
    — the environment / .env value, else its default. No other module reads EGERIA_PLATFORM_URL
    from the environment (the ban test enforces it): two sources once disagreed, and a direct read
    saw '' where the configured default existed."""
    return get_config().egeria.platform_url


def egeria_view_server() -> str:
    """THE Egeria view server: `config.egeria.view_server` (same reasoning)."""
    return get_config().egeria.view_server


class MissingDatabaseSetting(RuntimeError):
    """A shared-Postgres setting RE needs is unset (TR-12). Names the variable(s), never a value."""


#: The search path of the three shared-Postgres URLs (registry, feedback, metrics), as their old defaults had it.
_SHARED_SEARCH_PATH = "resource_explorer"


def shared_postgres_url(pg: "PgVectorConfig") -> str:
    """The shared-Postgres URL from PGVECTOR_HOST/PORT/DBNAME/USER/PASSWORD, or "" when PGVECTOR_PASSWORD is unset."""
    if not pg.password:
        return ""
    from urllib.parse import quote

    return (f"postgresql://{quote(pg.db_user, safe='')}:{quote(pg.password, safe='')}@{pg.host}:{pg.port}/"
            f"{pg.dbname}?options=-csearch_path%3D{_SHARED_SEARCH_PATH}")


def require_database_url(url: str, env_name: str, what: str) -> str:
    """`url`, or MissingDatabaseSetting naming `env_name` and PGVECTOR_PASSWORD (never a value)."""
    if url:
        return url
    raise MissingDatabaseSetting(
        f"RE cannot open its {what}: neither {env_name} nor PGVECTOR_PASSWORD is set. Set PGVECTOR_PASSWORD (the "
        f"shared Postgres password) or {env_name} in the .env file. There is no built-in password any more (TR-12).")


def require_pgvector_password(pg: "PgVectorConfig") -> str:
    """PGVECTOR_PASSWORD, or MissingDatabaseSetting naming it (never a value)."""
    if pg.password:
        return pg.password
    raise MissingDatabaseSetting(
        "RE cannot connect to the shared Postgres (pgvector): PGVECTOR_PASSWORD is not set. Set it in the .env file. "
        "There is no built-in password any more (TR-12).")


#: (env var, what it is, how to read and write it on an ExplorerConfig) for each shared-Postgres URL.
DATABASE_URL_SETTINGS = (
    ("REGISTRY_DATABASE_URL", "registry", lambda c: c.registry, "database_url"),
    ("FEEDBACK_DATABASE_URL", "feedback store", lambda c: c.feedback, "database_url"),
    ("METRICS_DATABASE_URL", "metrics store", lambda c: c.observability, "metrics_database_url"),
)


def missing_database_urls(cfg: "ExplorerConfig | None" = None) -> list[str]:
    """The URL settings still empty after get_config() filled them: neither the URL nor PGVECTOR_PASSWORD is set.
    Names only."""
    cfg = cfg or get_config()
    return [env for env, _what, holder, attr in DATABASE_URL_SETTINGS if not getattr(holder(cfg), attr)]


def check_database_settings_at_startup(cfg: "ExplorerConfig | None" = None) -> None:
    """Fail closed at startup with one clear message naming what is unset (TR-12); the values are never shown.

    A missing registry, feedback or metrics URL refuses the start. A missing PGVECTOR_PASSWORD with all three URLs
    set (a SQLite dev registry, say) is logged by name and refused where it is used (`require_pgvector_password`:
    the vector store), since nothing else needs it."""
    cfg = cfg or get_config()
    missing = missing_database_urls(cfg)
    if missing:
        raise MissingDatabaseSetting(
            "RE cannot start: these shared-Postgres settings are not set: " + ", ".join(missing + ["PGVECTOR_PASSWORD"])
            + ". Set PGVECTOR_PASSWORD in the .env file (it also fills the registry, feedback and metrics URLs), or "
            "set each URL itself. There is no built-in password any more (TR-12).")
    if not cfg.pgvector.password:
        log.warning("PGVECTOR_PASSWORD is not set: the vector store (chat, retrieval) will refuse to connect until "
                       "it is (TR-12: there is no built-in password any more)")


# ── The service account's variable names (TR-37, owner decision 2026-11-17) ─────────────────────────
#: new name -> the old name read for one release. Remove the old names after 6.3 (Architect ruling TR-37 §2).
LEGACY_DAEMON_ENV = {
    "RE_DAEMON_USER_ID": "EGERIA_USER_ID",
    "RE_DAEMON_USER_PASSWORD": "EGERIA_USER_PASSWORD",
}
#: pyegeria's own fallback identity (settings.User_Profile) reads these two. They are pyegeria's CLI convention
#: for running its tools as yourself in a shell, so they must not be in a server process's environment at all.
PYEGERIA_CLI_ENV = ("EGERIA_USER", "EGERIA_USER_PASSWORD")
_daemon_env_warned = False


def _setting_value(name: str, environ: dict[str, str], env_files: tuple) -> str:
    """The effective value of one setting: the process environment, else the `.env` files (later wins), as
    pydantic-settings reads them. Used only to compare and to say which names are set, never to report a value."""
    if environ.get(name, "") != "":
        return environ[name]
    value = ""
    try:
        from dotenv import dotenv_values
        for f in env_files:
            if Path(f).is_file():
                value = dotenv_values(f).get(name) or value
    except Exception:  # noqa: BLE001 - a .env that cannot be read is pydantic-settings' error, not this check's
        return value
    return value


def daemon_env_findings(environ: dict[str, str] | None = None, env_files: tuple | None = None) -> list[str]:
    """What is wrong with how the service account's variables are named, as warning sentences. Names only: no
    sentence carries a value (a password's length, prefix or fingerprint included). Empty list: nothing to say.

      - old name set, new name not: the old name is used, once-a-release warning naming both;
      - both set and different: the new name wins, and it says so;
      - EGERIA_USER / EGERIA_USER_PASSWORD present in the process environment: pyegeria's fallback identity
        would read them (TR-37 §3)."""
    environ = dict(os.environ if environ is None else environ)
    files = _ENV_FILES if env_files is None else env_files
    out: list[str] = []
    old_only: list[str] = []
    for new, old in LEGACY_DAEMON_ENV.items():
        new_v, old_v = _setting_value(new, environ, files), _setting_value(old, environ, files)
        if old_v and not new_v:
            old_only.append(f"{old} -> {new}")
        elif old_v and new_v and old_v != new_v:
            out.append(f"{new} and {old} are both set and differ: {new} is used; remove {old}")
    if old_only:
        out.insert(0, "the service account is set under deprecated names, read for one more release (removed after "
                      "6.3); rename: " + "; ".join(old_only))
    present = [n for n in PYEGERIA_CLI_ENV if environ.get(n, "") != ""]
    if present:
        out.append(f"{' and '.join(present)} {'is' if len(present) == 1 else 'are'} set in this server process's "
                   "environment: they are pyegeria's CLI convention for running its tools as yourself in a shell, and "
                   "pyegeria's fallback identity reads them. Unset them for a server (RE_DAEMON_USER_ID / "
                   "RE_DAEMON_USER_PASSWORD are the service account)")
    return out


def warn_daemon_env_once() -> list[str]:
    """Log `daemon_env_findings` once per process, at WARNING. Returns what it logged ([] after the first call)."""
    global _daemon_env_warned
    if _daemon_env_warned:
        return []
    _daemon_env_warned = True
    findings = daemon_env_findings()
    for line in findings:
        logging.getLogger(__name__).warning("service account: %s", line)
    return findings


def get_config() -> ExplorerConfig:
    global _config
    if _config is None:
        _config = ExplorerConfig()
        warn_daemon_env_once()
        # TR-12: the three shared-Postgres URLs come from PGVECTOR_* when not set themselves; empty when
        # PGVECTOR_PASSWORD is unset too, and each user then refuses with require_database_url().
        for _env, _what, holder, attr in DATABASE_URL_SETTINGS:
            if not getattr(holder(_config), attr):
                setattr(holder(_config), attr, shared_postgres_url(_config.pgvector))
        # Apply the resolved model tier on top of the pydantic-parsed llm/rag
        # blocks: Ollama model, num_ctx, and the RAG context token budget.
        # See resolve_llm_tier_config()'s docstring for override precedence.
        tier_cfg = get_llm_tier_config()
        _config.llm.ollama.tier = tier_cfg.tier
        _config.llm.ollama.model = tier_cfg.model
        _config.llm.ollama.num_ctx = tier_cfg.num_ctx
        _config.rag.budget_tokens = tier_cfg.rag_context_budget_tokens
    return _config
