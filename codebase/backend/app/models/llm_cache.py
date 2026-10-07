"""What the local LLM said, kept so it's never asked the same question twice (Stage 7 follow-ups).

- `job_type_guess`: the job type the LLM read from a listing the rules couldn't classify.
  Keyed on a hash of the listing text and the model, like the embedding cache, so an edited
  listing or a different model asks again.
- `similar_title`: related job titles the LLM suggested for a keyword ("Include similar
  listings"). One row per keyword, shared by every dashboard that uses it, and editable. A
  saved list is never asked for again, edited or not; `edited` records that you changed it.
"""

from datetime import datetime

from sqlalchemy import JSON, Column, UniqueConstraint
from sqlmodel import Field, SQLModel

from app.models.base import UTCDateTime


class JobTypeGuess(SQLModel, table=True):
    __tablename__ = "job_type_guess"
    __table_args__ = (UniqueConstraint("content_hash", "model"),)

    id: int | None = Field(default=None, primary_key=True)
    content_hash: str  # sha256 of the title, company and description the LLM read
    model: str
    job_type: str | None = None  # a JobType value, or None = the listing doesn't say
    created_at: datetime = Field(sa_type=UTCDateTime)


class SimilarTitle(SQLModel, table=True):
    __tablename__ = "similar_title"

    id: int | None = Field(default=None, primary_key=True)
    keyword: str = Field(unique=True)  # lowercased and trimmed
    titles: list[str] = Field(sa_column=Column(JSON, nullable=False))
    model: str  # what suggested them
    edited: bool = False  # you changed the list (shown for information; nothing regenerates)
    created_at: datetime = Field(sa_type=UTCDateTime)
    updated_at: datetime = Field(sa_type=UTCDateTime)
