"""add users table and runs.user_id (runs belong to a signed-in person)

Revision ID: d7e3a91b5c42
Revises: c4a8d2e61f33
Create Date: 2026-12-08 18:20:00.000000

"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = 'd7e3a91b5c42'
down_revision: str | Sequence[str] | None = 'c4a8d2e61f33'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema. Existing runs keep user_id NULL and stay visible to their owner fingerprint."""
    op.create_table(
        'users',
        sa.Column('id', sa.String(length=32), nullable=False),
        sa.Column('login', sa.String(length=39), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.Column('last_seen_at', sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint('id'),
    )
    with op.batch_alter_table('runs') as batch:  # batch mode: SQLite-safe
        batch.add_column(sa.Column('user_id', sa.String(length=32), nullable=True))
        batch.create_foreign_key('fk_runs_user_id_users', 'users', ['user_id'], ['id'])
        batch.create_index('ix_runs_user_id_created_at', ['user_id', 'created_at'], unique=False)


def downgrade() -> None:
    """Downgrade schema. Drops who started each run (the owner fingerprint still scopes them)."""
    with op.batch_alter_table('runs') as batch:
        batch.drop_index('ix_runs_user_id_created_at')
        batch.drop_constraint('fk_runs_user_id_users', type_='foreignkey')
        batch.drop_column('user_id')
    op.drop_table('users')
