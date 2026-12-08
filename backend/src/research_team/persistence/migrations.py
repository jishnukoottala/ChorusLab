"""Apply Alembic migrations programmatically (used by the evaluation CLI and the test helpers).

Do not call from inside a running event loop (Alembic's async env starts its own): in async
code use `await asyncio.to_thread(upgrade_to_head, url)`.
"""

from __future__ import annotations

from alembic import command
from alembic.config import Config

from research_team.config import REPO_ROOT

BACKEND_DIR = REPO_ROOT / "backend"


def alembic_config(database_url: str) -> Config:
    config = Config(str(BACKEND_DIR / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
    config.set_main_option("sqlalchemy.url", database_url.replace("%", "%%"))  # ConfigParser escaping
    config.attributes["skip_logging"] = True
    return config


def upgrade_to_head(database_url: str) -> None:
    command.upgrade(alembic_config(database_url), "head")


def downgrade_to_base(database_url: str) -> None:
    command.downgrade(alembic_config(database_url), "base")
