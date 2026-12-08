"""add runs.llm_provider (per-run provider pin)

Revision ID: 9b1f4c2a7d10
Revises: 355e0343bf5e
Create Date: 2026-11-20 10:05:00.000000

"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = '9b1f4c2a7d10'
down_revision: str | Sequence[str] | None = '355e0343bf5e'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table('runs') as batch:  # batch mode: SQLite-safe
        batch.add_column(sa.Column('llm_provider', sa.String(length=16), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('runs') as batch:
        batch.drop_column('llm_provider')
