"""DbCallLog saves records and never lets a database problem break the call it describes."""

from sqlalchemy import Engine
from sqlmodel import Session, SQLModel, select

from app.llm import CallRecord
from app.llm.calls import DbCallLog
from app.models import LLMCall

RECORD = CallRecord(
    provider="ollama",
    model="qwen3:14b",
    operation="generate",
    purpose="job_type",
    latency_ms=812,
    input_tokens=120,
    output_tokens=15,
)


def test_a_record_becomes_a_row(engine: Engine) -> None:
    DbCallLog(engine).record(RECORD)
    with Session(engine) as session:
        [row] = session.exec(select(LLMCall)).all()
    assert (row.provider, row.model, row.operation, row.purpose) == (
        "ollama",
        "qwen3:14b",
        "generate",
        "job_type",
    )
    assert (row.latency_ms, row.input_tokens, row.output_tokens) == (812, 120, 15)
    assert row.cost_usd is None and row.error is None
    assert row.created_at.tzinfo is not None


def test_a_database_error_is_swallowed(engine: Engine) -> None:
    SQLModel.metadata.drop_all(engine, tables=[LLMCall.__table__])  # type: ignore[attr-defined]
    DbCallLog(engine).record(RECORD)  # no table: logs a warning, doesn't raise
