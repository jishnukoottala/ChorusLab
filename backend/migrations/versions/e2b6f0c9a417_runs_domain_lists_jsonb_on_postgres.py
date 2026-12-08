"""runs.allow_domains and runs.block_domains as JSONB on PostgreSQL (match the models)

Migration c4a8d2e61f33 created them as plain JSON, while the models use JSONB on PostgreSQL like every other
JSON column. SQLite has one JSON type, so this migration does nothing there.

Revision ID: e2b6f0c9a417
Revises: d7e3a91b5c42
Create Date: 2026-12-08 19:00:00.000000

"""
from collections.abc import Sequence

from alembic import op

# revision identifiers, used by Alembic.
revision: str = 'e2b6f0c9a417'
down_revision: str | Sequence[str] | None = 'd7e3a91b5c42'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

COLUMNS = ('allow_domains', 'block_domains')


def _retype(to: str) -> None:
    if op.get_bind().dialect.name != 'postgresql':
        return
    for column in COLUMNS:  # drop the default first: Postgres will not cast a column default automatically
        op.execute(f"ALTER TABLE runs ALTER COLUMN {column} DROP DEFAULT")
        op.execute(f"ALTER TABLE runs ALTER COLUMN {column} TYPE {to} USING {column}::{to}")
        op.execute(f"ALTER TABLE runs ALTER COLUMN {column} SET DEFAULT '[]'::{to}")


def upgrade() -> None:
    """Upgrade schema."""
    _retype('jsonb')


def downgrade() -> None:
    """Downgrade schema."""
    _retype('json')
