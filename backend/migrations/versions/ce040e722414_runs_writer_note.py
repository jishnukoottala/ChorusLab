"""runs.writer_note: the person's note to the report writer

Given with the topic on the new-run form (owner request 2026-12-14): the person's wishes for the report's sections,
order or content, screened by the input gate and passed to the planner and the writer. Existing runs have none.

Revision ID: ce040e722414
Revises: f4a9c2d71e38
Create Date: 2026-12-14 10:45:00.000000

"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = 'ce040e722414'
down_revision: str | Sequence[str] | None = 'f4a9c2d71e38'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table('runs') as batch:  # batch mode: SQLite-safe
        batch.add_column(sa.Column('writer_note', sa.Text(), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('runs') as batch:
        batch.drop_column('writer_note')
