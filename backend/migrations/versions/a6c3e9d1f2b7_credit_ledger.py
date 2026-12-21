"""credit_ledger and runs.credits_settled_micro (ADR-011, T-113)

Credits for regular users: an append-only ledger per person, and on each run what has been debited so far. Existing
runs keep NULL (not paid in credits), so nobody is charged for spend from before credits existed (Q-17).

Revision ID: a6c3e9d1f2b7
Revises: ce040e722414
Create Date: 2026-12-20 17:00:00.000000

"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = 'a6c3e9d1f2b7'
down_revision: str | Sequence[str] | None = 'ce040e722414'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        'credit_ledger',
        sa.Column('id', sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column('user_id', sa.String(length=32), nullable=False),
        sa.Column('kind', sa.String(length=16), nullable=False),
        sa.Column('amount_micro', sa.BigInteger(), nullable=False),
        sa.Column('run_id', sa.String(length=36), nullable=True),
        sa.Column('actor', sa.String(length=64), nullable=True),
        sa.Column('note', sa.String(length=200), nullable=True),
        sa.Column('idempotency_key', sa.String(length=96), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['user_id'], ['users.id'], name='fk_credit_ledger_user_id_users', ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['run_id'], ['runs.id'], name='fk_credit_ledger_run_id_runs', ondelete='SET NULL'),
        sa.UniqueConstraint('idempotency_key', name='uq_credit_ledger_idempotency_key'),
    )
    op.create_index('ix_credit_ledger_user_id_created_at', 'credit_ledger', ['user_id', 'created_at'])
    with op.batch_alter_table('runs') as batch:  # batch mode: SQLite-safe
        batch.add_column(sa.Column('credits_settled_micro', sa.BigInteger(), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('runs') as batch:
        batch.drop_column('credits_settled_micro')
    op.drop_index('ix_credit_ledger_user_id_created_at', table_name='credit_ledger')
    op.drop_table('credit_ledger')
