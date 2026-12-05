"""drop llm_call.cost_usd (the paid Claude provider was dropped, ADR 0032)

Revision ID: 0010
Revises: 0009
Create Date: 2026-12-05

The column was only ever NULL: Ollama is local and free, and the Claude provider that would have
filled it was never built. Dropping it loses no data.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0010"
down_revision: str | Sequence[str] | None = "0009"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    # SQLite can't always drop a column in place; batch mode copies the table without it.
    with op.batch_alter_table("llm_call") as batch_op:
        batch_op.drop_column("cost_usd")


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table("llm_call") as batch_op:
        batch_op.add_column(sa.Column("cost_usd", sa.Float(), nullable=True))
