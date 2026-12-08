"""add runs.allow_domains and runs.block_domains (per-run site lists)

Revision ID: c4a8d2e61f33
Revises: 9b1f4c2a7d10
Create Date: 2026-12-07 22:50:00.000000

"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = 'c4a8d2e61f33'
down_revision: str | Sequence[str] | None = '9b1f4c2a7d10'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema. Existing runs get empty lists (no restriction)."""
    with op.batch_alter_table('runs') as batch:  # batch mode: SQLite-safe
        batch.add_column(sa.Column('allow_domains', sa.JSON(), nullable=False, server_default='[]'))
        batch.add_column(sa.Column('block_domains', sa.JSON(), nullable=False, server_default='[]'))


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('runs') as batch:
        batch.drop_column('block_domains')
        batch.drop_column('allow_domains')
