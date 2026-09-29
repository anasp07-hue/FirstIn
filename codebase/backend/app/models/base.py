"""Shared database pieces: the constraint naming convention and a UTC datetime column type.

Import this before any table is defined (app/models/__init__.py does), because the naming
convention only applies to tables created after it's set.
"""

from datetime import UTC, datetime

from sqlalchemy import DateTime
from sqlalchemy.engine import Dialect
from sqlalchemy.types import TypeDecorator
from sqlmodel import SQLModel

# Every index and constraint gets a predictable name. SQLite can't ALTER a constraint, so
# Alembic's batch mode rebuilds the table instead, and it can only drop or change a constraint
# that has a name.
SQLModel.metadata.naming_convention = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class UTCDateTime(TypeDecorator[datetime]):
    """A datetime stored as UTC and read back timezone-aware.

    SQLite has no timezone type, so SQLAlchemy hands back naive datetimes, and comparing those
    with the aware ones from the sources raises TypeError. This refuses naive values on write
    (they'd be ambiguous) and attaches UTC on read.
    """

    impl = DateTime
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError(f"naive datetime {value!r}; pass a timezone-aware one")
        return value.astimezone(UTC).replace(tzinfo=None)

    def process_result_value(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        return value.replace(tzinfo=UTC) if value is not None else None
