"""search sources: run states, call counts and since-dates (Stage 9b, ADR 0026)

- source_run.not_run_reason / incomplete_reason: "not run" (no key, budget spent) is told apart
  from "failed", and a search that stopped partway is marked incomplete.
- source_call_count: requests per source per UTC day, checked against API quotas.
- search_watermark: per dashboard and search source, when its last complete search started.

Only new tables and nullable columns, so existing rows are untouched.

Revision ID: 0009
Revises: 0008
Create Date: 2026-11-03

"""

from collections.abc import Sequence

import sqlalchemy as sa
import sqlmodel  # autogenerate writes sqlmodel.sql.sqltypes.AutoString
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0009"
down_revision: str | Sequence[str] | None = "0008"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "source_call_count",
        sa.Column("source", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("day", sa.Date(), nullable=False),
        sa.Column("calls", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("source", "day", name=op.f("pk_source_call_count")),
    )
    op.create_table(
        "search_watermark",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("dashboard_id", sa.Integer(), nullable=False),
        sa.Column("source", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("board", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("query_hash", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("last_searched_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["dashboard_id"],
            ["dashboard.id"],
            name=op.f("fk_search_watermark_dashboard_id_dashboard"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_search_watermark")),
        sa.UniqueConstraint(
            "dashboard_id",
            "source",
            "board",
            name=op.f("uq_search_watermark_dashboard_id_source_board"),
        ),
    )
    with op.batch_alter_table("search_watermark", schema=None) as batch_op:
        batch_op.create_index(
            batch_op.f("ix_search_watermark_dashboard_id"), ["dashboard_id"], unique=False
        )

    with op.batch_alter_table("source_run", schema=None) as batch_op:
        batch_op.add_column(sa.Column("not_run_reason", sa.Text(), nullable=True))
        batch_op.add_column(sa.Column("incomplete_reason", sa.Text(), nullable=True))


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table("source_run", schema=None) as batch_op:
        batch_op.drop_column("incomplete_reason")
        batch_op.drop_column("not_run_reason")

    with op.batch_alter_table("search_watermark", schema=None) as batch_op:
        batch_op.drop_index(batch_op.f("ix_search_watermark_dashboard_id"))
    op.drop_table("search_watermark")
    op.drop_table("source_call_count")
