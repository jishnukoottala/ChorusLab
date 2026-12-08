"""Apply Alembic migrations to a throwaway database (shared by API tests and the E2E server)."""

from __future__ import annotations

from research_team.persistence.migrations import upgrade_to_head as migrate

__all__ = ["migrate"]
