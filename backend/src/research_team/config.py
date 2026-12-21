"""Typed application settings, loaded from environment variables / .env (NFR-16)."""

from __future__ import annotations

import re
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Literal
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from pydantic import AliasChoices, Field, SecretStr, ValidationInfo, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

from research_team.core.domains import normalise_list
from research_team.llm.types import parse_route

REPO_ROOT = Path(__file__).resolve().parents[3]
ProviderName = Literal["openai", "anthropic", "gemini"]
DEFAULT_PROVIDER_ORDER: tuple[ProviderName, ...] = ("openai", "anthropic", "gemini")
CsvList = NoDecode  # marker: parse comma-separated env values ourselves (see _split_csv)

_POSTGRES_SCHEMES = {"postgres", "postgresql", "postgresql+asyncpg", "postgresql+psycopg"}


def _postgres_url(url: str, scheme: str, rename: dict[str, str], drop: frozenset[str]) -> str:
    parts = urlsplit(url)
    if parts.scheme not in _POSTGRES_SCHEMES:
        return url  # SQLite and anything else pass through untouched
    query = [(rename.get(key, key), value) for key, value in parse_qsl(parts.query) if key not in drop]
    return urlunsplit((scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))


def sqlalchemy_database_url(url: str) -> str:
    """The URL SQLAlchemy and Alembic use. Accepts a standard Postgres URL as Neon or Render print it
    (`postgresql://...?sslmode=require&channel_binding=require`): asyncpg takes `ssl`, not libpq's `sslmode`,
    and rejects `channel_binding`."""
    return _postgres_url(url, "postgresql+asyncpg", {"sslmode": "ssl"}, frozenset({"channel_binding"}))


def psycopg_dsn(url: str) -> str:
    """The libpq DSN for LangGraph's Postgres checkpointer (psycopg), from either URL form."""
    return _postgres_url(url, "postgresql", {"ssl": "sslmode"}, frozenset())


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(REPO_ROOT / ".env", ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
        populate_by_name=True,  # Settings(database_url=...) in code and tests, despite the env aliases below
    )

    # --- App ---
    app_env: Literal["local", "test", "staging", "production"] = "local"
    log_level: str = "INFO"
    # The browser never calls this API directly (the Next.js BFF does, server to server), so CORS is off by
    # default. Only list origins here if some other browser client must call the API.
    cors_origins: Annotated[list[str], CsvList] = Field(default_factory=list)
    # Sites no run may use, whatever the person asks for (ADR-007). Comma-separated bare domains; a bad entry
    # stops startup.
    blocked_domains: Annotated[list[str], CsvList] = Field(default_factory=list)

    # --- Auth & API rate limits (NFR-07, NFR-08) ---
    api_tokens: Annotated[list[SecretStr], CsvList] = Field(default_factory=list)  # rotation
    # Tokens held only by the Next.js server when it signs people in itself (GitHub sign-in). A request with one of
    # these must name the signed-in person in X-ChorusLab-User, and runs are owned per person, not per token.
    proxy_tokens: Annotated[list[SecretStr], CsvList] = Field(default_factory=list)
    # The admin (ADR-011): signed-in people with these GitHub ids ("gh:<number>", comma-separated) see the run mode,
    # cost caps, costs, model names and the full trace, and may call /api/admin/*. Empty = nobody signed in is admin
    # (fail closed). Callers with a plain API token (eval harness, tests, token sign-in) are always admin.
    admin_user_ids: Annotated[list[str], CsvList] = Field(default_factory=list)
    rate_limit_requests_per_minute: int = 120
    rate_limit_runs_per_hour: int = 20
    # Failed-authentication throttle (T-17): after this many wrong tokens from one client address within a
    # minute that address is refused outright (even with a valid token) until its allowance refills.
    auth_failures_per_minute: int = Field(default=10, ge=1)
    # Rejected free text (input gate, ADR-006): after this many refusals per token within an hour that token may not
    # submit free text until the allowance refills. Slows anyone probing for a phrasing that gets through.
    input_rejections_per_hour: int = Field(default=10, ge=1)
    # Take the client address from X-Forwarded-For (right-most entry). Enable ONLY behind a proxy that
    # appends the real client address; otherwise a client could choose its own address and dodge the throttle.
    trust_forwarded_for: bool = False
    max_concurrent_runs: int = 3

    # --- Persistence (NFR-13) ---
    # Neon's CLI writes both a pooled DATABASE_URL and a direct DATABASE_URL_UNPOOLED. asyncpg and the LangGraph
    # checkpointer need the direct one, so it wins when present. Unset = local SQLite.
    database_url: str = Field(
        default=f"sqlite+aiosqlite:///{REPO_ROOT / 'backend' / 'data' / 'research.db'}",
        validation_alias=AliasChoices("DATABASE_URL_UNPOOLED", "DATABASE_URL"),
    )
    # Refuse to start on SQLite. Set on hosts with a throwaway disk (Render free): there a missing or blank
    # DATABASE_URL silently falls back to a SQLite file that is wiped on every restart, and runs vanish.
    require_postgres: bool = False

    # --- LLM gateway (FR-15, NFR-04) ---
    llm_provider_order: Annotated[list[ProviderName], CsvList] = Field(
        default_factory=lambda: list(DEFAULT_PROVIDER_ORDER)
    )
    openai_api_key: SecretStr | None = None
    openai_base_url: str | None = None
    # GPT-6 since 2026-12-10: terra as writer and luna as researcher beat gpt-4.1 / 4.1-mini on the same 12 topics
    # (judge 95% vs 88% supported, 12/12 expectations met, $0.131 vs $0.156 per run). gpt-6.2-sol scored lower.
    openai_model_strong: str = "gpt-6.1-terra"
    openai_model_fast: str = "gpt-6-luna"
    anthropic_api_key: SecretStr | None = None
    # claude-sonnet-4-5 was retired 2026-11-30. claude-sonnet-5-5 rejects the forced tool_choice the adapter uses.
    anthropic_model_strong: str = "claude-sonnet-5"
    anthropic_model_fast: str = "claude-haiku-4-5"
    google_gemini_api_key: SecretStr | None = None
    # Flash-lite for both tiers: gemini-3.8-flash was measured at ~55 s for a trivial prompt (2026-11-20),
    # which blows the 60 s gateway timeout. Raise GEMINI_MODEL_STRONG when capacity recovers.
    gemini_model_strong: str = "gemini-3.1-flash-lite"
    gemini_model_fast: str = "gemini-3.1-flash-lite"
    # Who verifies the writer's claims: "provider[:model],..." in order. A different provider from the writer makes
    # the check more independent. Blank = the normal LLM_PROVIDER_ORDER. A run pinned to one provider ignores it.
    # Anthropic first (2026-12-10 eval: same accuracy as Gemini Hydrogen, faster, about 27% cheaper runs).
    critic_route: str = "anthropic,gemini:gemini-4-hydrogen"
    # Who writes and revises the research plan, in the same form. Planning is a short structured task, so it uses
    # the newest cheap model of each provider (model lists checked 2026-12-10). Blank = the normal order.
    planner_route: str = "openai:gpt-6-luna,anthropic:claude-haiku-5-5,gemini:gemini-3.1-flash-lite"
    # Who makes the report check's one relevance call (ADR-009 part B), in the same form. Cheap tier, and not the
    # writer's vendor (the writer uses LLM_PROVIDER_ORDER, OpenAI first). Blank = the normal order.
    verifier_route: str = "anthropic:claude-haiku-5-5,gemini:gemini-3.1-flash-lite"
    llm_timeout_seconds: float = 60.0
    llm_max_retries: int = 2
    llm_requests_per_minute: int = 60  # per provider
    llm_max_concurrency: int = 8  # per provider
    circuit_breaker_failure_threshold: int = 3
    circuit_breaker_cooldown_seconds: float = 30.0
    pricing_file: Path = REPO_ROOT / "config" / "pricing.yaml"
    # Measured usage per run (generated by scripts/cost_model.py); prices the estimate on the plan review card.
    cost_profile_file: Path = REPO_ROOT / "config" / "cost_profile.yaml"
    # What the input gate refuses (ADR-006). A broken file stops the server at startup.
    content_policy_file: Path = REPO_ROOT / "config" / "content_policy.yaml"
    # Source types and ratings for the report check (ADR-009 part B). A broken file stops the server at startup.
    source_quality_file: Path = REPO_ROOT / "config" / "source_quality.yaml"

    # --- Tools (NFR-03, NFR-06) ---
    tavily_api_key: SecretStr | None = None
    tool_timeout_seconds: float = 15.0
    tool_max_retries: int = 3
    search_results_per_query: int = 5
    max_sources_per_question: int = 4
    max_page_chars: int = 24_000
    max_download_bytes: int = 3_000_000
    outbound_proxy: str | None = None  # e.g. http://proxy.example.com:8080

    # --- Run limits (NFR-01, NFR-02) ---
    max_sub_questions: int = 5
    # Plan review (ADR-008): planner revisions a person may ask for per run, and how long a paused plan waits.
    plan_max_rounds: int = Field(default=3, ge=0)
    plan_approval_ttl_hours: float = Field(default=24.0, gt=0)
    # "Not what I needed" follow-up rounds (ADR-009): approved rounds per run, and each round's own cost allowance.
    followup_max_rounds: int = Field(default=2, ge=0)
    followup_max_cost_usd: float = Field(default=0.15, gt=0)
    max_revisions: int = 2
    max_steps: int = 40
    max_tokens: int = 300_000
    max_cost_usd: float = 0.50
    # Aggregate ceilings over rolling windows (T-19). The monthly default is the brief's $300 ceiling;
    # the daily one stops a burst early (it is about 3x an average day at 50 runs/day).
    max_daily_cost_usd: float = Field(default=25.0, gt=0)
    max_monthly_cost_usd: float = Field(default=300.0, gt=0)
    # Optional per-person 24-hour ceiling (same accounting as the aggregate ones). Unset = no per-person limit.
    max_user_daily_cost_usd: float | None = Field(default=None, gt=0)
    researcher_concurrency: int = 4
    # Credits for regular users (ADR-011): 1 credit = 1 US cent. Welcome grant on first visit, and the range of the
    # per-run credit cap a person picks (never above what they have available).
    welcome_credits: int = Field(default=50, ge=0)
    user_min_run_credits: int = Field(default=10, ge=1)
    user_max_run_credits: int = Field(default=30, ge=1)

    # --- Observability (NFR-09) ---
    langfuse_public_key: SecretStr | None = None
    langfuse_secret_key: SecretStr | None = None
    langfuse_host: str = "https://cloud.langfuse.com"

    @field_validator("api_tokens", "proxy_tokens", "cors_origins", "llm_provider_order", "blocked_domains",
                     "admin_user_ids", mode="before")
    @classmethod
    def _split_csv(cls, value: object) -> object:
        if isinstance(value, str):
            return [item.strip() for item in value.split(",") if item.strip()]
        return value

    @field_validator("admin_user_ids")
    @classmethod
    def _valid_admin_ids(cls, value: list[str]) -> list[str]:
        for entry in value:
            if not re.fullmatch(r"gh:[0-9]{1,20}", entry):
                raise ValueError(f"ADMIN_USER_IDS entry {entry!r} must look like gh:12345 (the numeric GitHub id)")
        return value

    @field_validator("blocked_domains")
    @classmethod
    def _valid_blocked_domains(cls, value: list[str]) -> list[str]:
        return normalise_list(value, "BLOCKED_DOMAINS")

    @field_validator(
        "openai_api_key", "anthropic_api_key", "google_gemini_api_key", "tavily_api_key",
        "langfuse_public_key", "langfuse_secret_key", "openai_base_url", "max_user_daily_cost_usd", mode="before",
    )
    @classmethod
    def _blank_is_unset(cls, value: object) -> object:
        """`KEY=` in .env means 'not configured', not 'configured with an empty key'."""
        return None if isinstance(value, str) and not value.strip() else value

    @field_validator("critic_route", "planner_route", "verifier_route")
    @classmethod
    def _valid_route(cls, value: str, info: ValidationInfo) -> str:
        for step in parse_route(value):
            if step.provider not in DEFAULT_PROVIDER_ORDER:
                raise ValueError(f"{str(info.field_name).upper()} names unknown provider {step.provider!r}")
        return value

    @property
    def langfuse_enabled(self) -> bool:
        return bool(self.langfuse_public_key and self.langfuse_secret_key)

    @field_validator("database_url")
    @classmethod
    def _driver_url(cls, value: str) -> str:
        return sqlalchemy_database_url(value)

    @property
    def is_sqlite(self) -> bool:
        return self.database_url.startswith("sqlite")

    @model_validator(mode="after")
    def _postgres_when_required(self) -> Settings:
        if self.require_postgres and self.is_sqlite:
            raise ValueError(
                "REQUIRE_POSTGRES is set but no Postgres URL was given: set DATABASE_URL (or DATABASE_URL_UNPOOLED, "
                "which wins when both are set) to the Neon direct connection string. Without it the API would use "
                "a local SQLite file that is lost on every restart."
            )
        return self

    @property
    def checkpoint_dsn(self) -> str:
        """Connection string for the Postgres checkpointer (psycopg, libpq parameters)."""
        return psycopg_dsn(self.database_url)


@lru_cache
def get_settings() -> Settings:
    return Settings()
