"""Apply Alembic migrations to a throwaway database (shared by API tests and the E2E server)."""

from __future__ import annotations

from research_team.persistence.migrations import downgrade_to_base
from research_team.persistence.migrations import upgrade_to_head as migrate


def reset(database_url: str) -> None:
    """Empty a shared database (the opt-in Postgres test run): every migration down, then up again."""
    downgrade_to_base(database_url)
    migrate(database_url)


__all__ = ["migrate", "reset"]
