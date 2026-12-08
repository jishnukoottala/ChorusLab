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
