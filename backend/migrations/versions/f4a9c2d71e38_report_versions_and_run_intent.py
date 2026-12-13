"""report_versions table, runs.intent and runs.audience (ADR-009)

Every report a run produces is kept: the first, then one per follow-up round. Existing runs get no version rows: the
service saves their current report as version 1 before it saves a follow-up's. Intent and audience are stored for
part C (T-89); existing runs read as "general" with no audience.

Revision ID: f4a9c2d71e38
Revises: e2b6f0c9a417
Create Date: 2026-12-13 03:00:00.000000

"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

# revision identifiers, used by Alembic.
revision: str = 'f4a9c2d71e38'
down_revision: str | Sequence[str] | None = 'e2b6f0c9a417'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

JSON = sa.JSON().with_variant(postgresql.JSONB(astext_type=sa.Text()), 'postgresql')


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        'report_versions',
        sa.Column('id', sa.Integer(), autoincrement=True, nullable=False),
        sa.Column('run_id', sa.String(length=36), nullable=False),
        sa.Column('version', sa.Integer(), nullable=False),
        sa.Column('trigger', sa.String(length=16), nullable=False),
        sa.Column('request', JSON, nullable=True),
        sa.Column('report_markdown', sa.Text(), nullable=False),
        sa.Column('result', JSON, nullable=False),
        sa.Column('cost_usd', sa.Float(), nullable=False),
        sa.Column('created_at', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['run_id'], ['runs.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('run_id', 'version', name='uq_report_versions_run_version'),
    )
    op.create_index(op.f('ix_report_versions_run_id'), 'report_versions', ['run_id'], unique=False)
    with op.batch_alter_table('runs') as batch:  # batch mode: SQLite-safe
        batch.add_column(sa.Column('intent', sa.String(length=24), server_default='general', nullable=False))
        batch.add_column(sa.Column('audience', sa.Text(), nullable=True))


def downgrade() -> None:
    """Downgrade schema. Drops every saved report version except the latest, which stays on the run."""
    with op.batch_alter_table('runs') as batch:
        batch.drop_column('audience')
        batch.drop_column('intent')
    op.drop_index(op.f('ix_report_versions_run_id'), table_name='report_versions')
    op.drop_table('report_versions')
