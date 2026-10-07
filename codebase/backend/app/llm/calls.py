"""Saving CallRecords to the `llm_call` table (spec FR-28): what each model call cost in time
and tokens. This is *observability*: a record of what the system actually did, so slow or
failing calls show up in the data instead of only in someone's memory.
"""

import logging
from dataclasses import asdict
from datetime import UTC, datetime

from sqlalchemy import Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlmodel import Session

from app.llm.base import CallRecord
from app.models import LLMCall

log = logging.getLogger(__name__)


class DbCallLog:
    """Writes each record in its own short session.

    Its own session, so a call that failed is still recorded when the caller's work rolls back.
    Logging must never break the work it describes, so a database error only logs a warning.
    Callers must not hold a write transaction open while waiting on a model: SQLite allows one
    writer at a time, and this session would wait for it.
    """

    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def record(self, call: CallRecord) -> None:
        try:
            with Session(self._engine) as session:
                session.add(LLMCall(created_at=datetime.now(UTC), **asdict(call)))
                session.commit()
        except SQLAlchemyError as error:
            log.warning("couldn't save an LLM call record: %s", type(error).__name__)
