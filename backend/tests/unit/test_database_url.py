"""DATABASE_URL accepts a standard Postgres URL (Neon, Render) and yields the two driver forms the app needs."""

from __future__ import annotations

import pytest

from research_team.config import Settings, psycopg_dsn, sqlalchemy_database_url

NEON = "postgresql://alice:p%40ss@ep-cool-1.eu-central-1.aws.neon.tech/neondb?sslmode=require&channel_binding=require"


def test_a_neon_url_becomes_an_asyncpg_url_with_ssl() -> None:
    assert sqlalchemy_database_url(NEON) == (
        "postgresql+asyncpg://alice:p%40ss@ep-cool-1.eu-central-1.aws.neon.tech/neondb?ssl=require")


def test_the_checkpointer_gets_a_libpq_dsn_with_sslmode() -> None:
    assert psycopg_dsn(sqlalchemy_database_url(NEON)) == (
        "postgresql://alice:p%40ss@ep-cool-1.eu-central-1.aws.neon.tech/neondb?sslmode=require")
    assert psycopg_dsn(NEON).endswith("?sslmode=require&channel_binding=require"), "libpq keeps channel binding"


@pytest.mark.parametrize("scheme", ["postgres", "postgresql", "postgresql+asyncpg", "postgresql+psycopg"])
def test_every_postgres_spelling_maps_to_asyncpg(scheme: str) -> None:
    assert sqlalchemy_database_url(f"{scheme}://u:p@db:5432/app") == "postgresql+asyncpg://u:p@db:5432/app"


def test_sqlite_urls_pass_through_untouched() -> None:
    url = "sqlite+aiosqlite:////tmp/x.db"
    assert sqlalchemy_database_url(url) == url and psycopg_dsn(url) == url


def test_settings_normalise_database_url() -> None:
    settings = Settings(_env_file=None, database_url=NEON)  # type: ignore[call-arg]
    assert settings.database_url.startswith("postgresql+asyncpg://") and "ssl=require" in settings.database_url
    assert not settings.is_sqlite
    assert settings.checkpoint_dsn.startswith("postgresql://") and "sslmode=require" in settings.checkpoint_dsn


def test_the_direct_neon_url_wins_over_the_pooled_one(monkeypatch: pytest.MonkeyPatch) -> None:
    """`neon init` writes both; the pooled host (-pooler) breaks asyncpg's prepared statements."""
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@ep-x-pooler.neon.tech/db?sslmode=require")
    monkeypatch.setenv("DATABASE_URL_UNPOOLED", "postgresql://u:p@ep-x.neon.tech/db?sslmode=require")
    assert "-pooler" not in Settings(_env_file=None).database_url  # type: ignore[call-arg]


def test_database_url_alone_still_works(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DATABASE_URL_UNPOOLED", raising=False)
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@db/app")
    assert Settings(_env_file=None).database_url == "postgresql+asyncpg://u:p@db/app"  # type: ignore[call-arg]


def test_no_url_means_local_sqlite(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("DATABASE_URL_UNPOOLED", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    assert Settings(_env_file=None).is_sqlite  # type: ignore[call-arg]


def test_a_host_that_requires_postgres_refuses_to_start_on_sqlite(monkeypatch: pytest.MonkeyPatch) -> None:
    """Render's disk is wiped on restart: a silent SQLite fallback there made runs appear and then vanish."""
    monkeypatch.delenv("DATABASE_URL_UNPOOLED", raising=False)
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.setenv("REQUIRE_POSTGRES", "true")
    with pytest.raises(ValueError, match="REQUIRE_POSTGRES"):
        Settings(_env_file=None)  # type: ignore[call-arg]
    monkeypatch.setenv("DATABASE_URL", "postgresql://u:p@db/app")
    assert not Settings(_env_file=None).is_sqlite  # type: ignore[call-arg]
