"""match scores

Revision ID: 0002
Revises: 0001
Create Date: 2026-10-01

"""

from collections.abc import Sequence

import sqlalchemy as sa
import sqlmodel  # autogenerate writes sqlmodel.sql.sqltypes.AutoString
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0002"
down_revision: str | Sequence[str] | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    """Upgrade schema."""
    op.create_table(
        "match_score",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("job_id", sa.Integer(), nullable=False),
        sa.Column("total", sa.Integer(), nullable=False),
        sa.Column("priority", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("semantic", sa.Float(), nullable=True),
        sa.Column("keyword", sa.Float(), nullable=True),
        sa.Column("requirements", sa.Float(), nullable=True),
        sa.Column("explanation_json", sa.JSON(), nullable=False),
        sa.Column("resume_version", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("config_version", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("job_version", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("scored_at", sa.DateTime(), nullable=False),
        sa.ForeignKeyConstraint(
            ["job_id"], ["job.id"], name=op.f("fk_match_score_job_id_job"), ondelete="CASCADE"
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_match_score")),
        sa.UniqueConstraint("job_id", name=op.f("uq_match_score_job_id")),
    )


def downgrade() -> None:
    """Downgrade schema."""
    op.drop_table("match_score")
