"""dashboard filters and last viewed

Revision ID: 0005
Revises: 0004
Create Date: 2026-10-03

"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0005"
down_revision: str | Sequence[str] | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table("dashboard") as batch:
        # Existing rows get an empty filter set.
        batch.add_column(
            sa.Column("filters_json", sa.JSON(), nullable=False, server_default=sa.text("'{}'"))
        )
        batch.add_column(sa.Column("last_viewed_at", sa.DateTime(), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table("dashboard") as batch:
        batch.drop_column("last_viewed_at")
        batch.drop_column("filters_json")
