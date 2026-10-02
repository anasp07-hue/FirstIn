"""Cached embedding vectors (spec Stage 4b): one row per distinct text and model."""

from datetime import datetime

from sqlalchemy import JSON, Column, UniqueConstraint
from sqlmodel import Field, SQLModel

from app.models.base import UTCDateTime


class Embedding(SQLModel, table=True):
    __tablename__ = "embedding"
    __table_args__ = (UniqueConstraint("content_hash", "model"),)

    id: int | None = Field(default=None, primary_key=True)
    # sha256 of the exact text sent to the model (prefix included), so a changed text, prefix or
    # model is a cache miss and gets re-embedded.
    content_hash: str
    model: str
    vector: list[float] = Field(sa_column=Column(JSON, nullable=False))
    created_at: datetime = Field(sa_type=UTCDateTime)
