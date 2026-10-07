"""Related job titles suggested by the local LLM for "Include similar listings" (Stage 7 follow-up).

Keyword groups (data/keyword_groups.yaml) only know the synonyms someone wrote down. With the
toggle on, a refresh also asks the LLM once per *keyword* (not per job) for related titles, e.g.
"software engineer" -> "backend engineer", "full stack engineer". The list is saved in the
`similar_title` table, shared by every dashboard with that keyword, shown in the dashboard's edit
form, and editable there: remove an odd suggestion and the list becomes yours, never regenerated.

Suggestions become title-match phrases, so they are cleaned first: two to five words, plain
characters, at most eight per keyword. A one-word title like "Engineer" would match nearly
every job.
"""

import re
from collections.abc import Callable, Sequence
from datetime import UTC, datetime

from pydantic import BaseModel, Field
from sqlalchemy import Engine
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, col, select

from app.llm import LLMError, LLMProvider
from app.models import SimilarTitle

MAX_TITLES = 8
MAX_TITLE_CHARS = 60
TITLE = re.compile(r"[\w][\w +#./&-]*")  # letters, digits and the punctuation titles use

SYSTEM = """You help someone search job boards by job title.
Given a search term, reply with up to 8 other job titles that employers use for the same or
closely related roles, in the same field and at the same level (keep "intern" or "senior" if the
term has it). Each title is two to five words and is a real, common job title. Don't repeat the
search term, and don't include roles from other fields."""


class Suggestions(BaseModel):
    titles: list[str] = Field(max_length=12)


def normalize(keyword: str) -> str:
    return " ".join(keyword.split()).casefold()


def clean_titles(keyword: str, titles: Sequence[str]) -> list[str]:
    """The usable titles, in order: trimmed, two to five words, no repeats, not the keyword."""
    seen = {normalize(keyword)}
    kept: list[str] = []
    for title in titles:
        title = " ".join(title.split()).strip(" .,;:")
        words = len(title.split())
        if not (2 <= words <= 5 and len(title) <= MAX_TITLE_CHARS and TITLE.fullmatch(title)):
            continue
        if normalize(title) in seen:
            continue
        seen.add(normalize(title))
        kept.append(title)
    return kept[:MAX_TITLES]


def stored_titles(session: Session, keywords: Sequence[str]) -> dict[str, list[str]]:
    """Saved suggestions by normalized keyword. Keywords not asked about yet are left out."""
    wanted = list({normalize(keyword) for keyword in keywords})
    rows = session.exec(select(SimilarTitle).where(col(SimilarTitle.keyword).in_(wanted)))
    return {row.keyword: row.titles for row in rows}


def set_titles(session: Session, keyword: str, titles: Sequence[str], now: datetime) -> list[str]:
    """Replace a keyword's list with your own edit. Returns what was kept after cleaning."""
    kept = clean_titles(keyword, titles)
    for attempt in range(2):
        row = session.exec(select(SimilarTitle).where(SimilarTitle.keyword == normalize(keyword)))
        existing = row.first()
        if existing is None:
            existing = SimilarTitle(
                keyword=normalize(keyword), titles=kept, model="", created_at=now, updated_at=now
            )
        existing.titles = kept  # a new list, so SQLAlchemy sees the change
        existing.edited = True
        existing.updated_at = now
        session.add(existing)
        try:
            session.commit()
            return kept
        except IntegrityError:
            # A refresh saved a suggestion for this keyword meanwhile; update that row instead.
            session.rollback()
            if attempt == 1:
                raise
    raise AssertionError("unreachable")


class SimilarTitleFinder:
    """Callable on a dashboard's keywords: every saved or newly suggested related title.

    Asks the LLM only for keywords without a saved list. If the model can't be reached, it stops
    asking for the rest of the refresh and sets `problem`; nothing is saved, so the next refresh
    tries again.
    """

    def __init__(
        self,
        engine: Engine,
        llm: LLMProvider,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ) -> None:
        self._engine = engine
        self._llm = llm
        self._clock = clock
        self.asked = 0
        self.problem: str | None = None

    def __call__(self, keywords: Sequence[str]) -> list[str]:
        with Session(self._engine) as session:
            known = stored_titles(session, keywords)
        titles: list[str] = []
        for keyword in keywords:
            key = normalize(keyword)
            if key not in known and not self.problem:
                known[key] = self._ask(keyword)
            titles += known.get(key, [])
        return titles

    def _ask(self, keyword: str) -> list[str]:
        # No session is open while the model works.
        try:
            reply = self._llm.generate_json(
                SYSTEM, f"Search term: {keyword}", Suggestions, purpose="similar_titles"
            )
        except LLMError as error:
            self.problem = str(error)
            return []
        self.asked += 1
        titles = clean_titles(keyword, reply.titles)
        now = self._clock()
        try:
            with Session(self._engine) as session:
                session.add(
                    SimilarTitle(
                        keyword=normalize(keyword),
                        titles=titles,
                        model=self._llm.model,
                        created_at=now,
                        updated_at=now,
                    )
                )
                session.commit()
        except IntegrityError:
            # You edited it while the model was answering: your list wins.
            with Session(self._engine) as session:
                return stored_titles(session, [keyword]).get(normalize(keyword), [])
        return titles

    def describe(self) -> str:
        line = f"Asked the LLM for similar titles for {self.asked} keywords."
        return line + (f" Stopped asking: {self.problem}." if self.problem else "")
