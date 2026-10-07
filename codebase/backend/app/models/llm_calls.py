"""One row per request sent to a language model (spec FR-28, ADR 0015).

Embeddings served from the cache make no request, so they write no row. No prompt or reply text
is stored: prompts hold your resume.
"""

from datetime import datetime

from sqlalchemy import Text
from sqlmodel import Field, SQLModel

from app.models.base import UTCDateTime


class LLMCall(SQLModel, table=True):
    __tablename__ = "llm_call"

    id: int | None = Field(default=None, primary_key=True)
    created_at: datetime = Field(sa_type=UTCDateTime)
    provider: str  # "ollama" | "claude"
    model: str
    operation: str  # "generate" | "embed"
    purpose: str  # what it was for: "embed", "job_type", "tailor", ...
    latency_ms: int  # wall clock, including loading the model
    input_tokens: int | None = None
    output_tokens: int | None = None
    cost_usd: float | None = None  # None: local and free
    error: str | None = Field(default=None, sa_type=Text)  # None: the model answered usefully
