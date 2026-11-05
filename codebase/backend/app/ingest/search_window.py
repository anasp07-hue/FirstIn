"""The since-date sent to each search source (spec FR-8b, ADR 0026).

A *watermark* is how far a search has got: here, when a dashboard's last complete search of a
source started (`SearchWatermark`). The next search asks only for jobs posted since then, minus a
small overlap for listings the API indexed late. That's an *incremental fetch*: a daily refresh
asks for a day or two of jobs instead of a month, which is what keeps small quotas enough.

The watermark only holds while the search is the same. A *fingerprint* (a hash) of everything
that decides what's kept is stored with it; when keywords, filters or the source's own settings
change, the fingerprint changes and the search starts over with the full `max_age_days` window,
because jobs the old search left out were never stored.

    since_for(...)          pure: the date to send
    search_fingerprint(...) pure: the hash
    load / advance          the database side; advance only after a complete search was saved
"""

import hashlib
import json
from datetime import datetime, timedelta

from sqlmodel import Session, select

from app.config import SearchDefaults
from app.models import SearchWatermark
from app.sources.base import SearchQuery

# Bump when what the adapters send for the same search changes, so every since-date starts over
# with the full window. 2: internship searches add "intern" to the query (2026-11-04).
FINGERPRINT_VERSION = 2


def search_fingerprint(
    query: SearchQuery,
    search: SearchDefaults,
    search_settings: str,
    max_keywords: int | None = None,
) -> str:
    """sha256 of what decides which jobs a search keeps: the keywords the source sends (the first
    `max_keywords`), exclude words, filters and the source's own settings. Ignores the order and
    case of those keywords and the since-date itself."""
    sent = query.keywords[:max_keywords] if max_keywords is not None else query.keywords
    canonical = {
        "version": FINGERPRINT_VERSION,
        "keywords": sorted({keyword.casefold() for keyword in sent}),
        "exclude": sorted({word.casefold() for word in query.exclude_keywords}),
        # The local filters count too: a job they rejected was never stored, so widening one
        # needs the full window again.
        "search": search.model_dump(mode="json"),
        "source": search_settings,
    }
    text = json.dumps(canonical, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(text.encode()).hexdigest()


def since_for(
    last_searched_at: datetime | None,
    last_hash: str | None,
    query_hash: str,
    now: datetime,
    overlap_days: int,
    max_age_days: int | None,
) -> datetime | None:
    """The since-date for this search, or None for no date limit.

    First search, or a changed search: the full window (`max_age_days` back). Otherwise the last
    search's start minus `overlap_days`, but never further back than the window.
    """
    floor = now - timedelta(days=max_age_days) if max_age_days is not None else None
    if last_searched_at is None or last_hash != query_hash:
        return floor
    since = last_searched_at - timedelta(days=overlap_days)
    return max(since, floor) if floor is not None else since


def load_watermark(
    session: Session, dashboard_id: int, source: str, board: str
) -> SearchWatermark | None:
    return session.exec(
        select(SearchWatermark).where(
            SearchWatermark.dashboard_id == dashboard_id,
            SearchWatermark.source == source,
            SearchWatermark.board == board,
        )
    ).first()


def advance_watermark(
    session: Session,
    dashboard_id: int,
    source: str,
    board: str,
    query_hash: str,
    searched_at: datetime,
) -> None:
    """Record a complete search. Call it in the same transaction that saves its jobs: if the save
    rolls back, so does this, and the next refresh searches those dates again."""
    mark = load_watermark(session, dashboard_id, source, board)
    if mark is None:
        mark = SearchWatermark(
            dashboard_id=dashboard_id,
            source=source,
            board=board,
            query_hash=query_hash,
            last_searched_at=searched_at,
        )
    mark.query_hash, mark.last_searched_at = query_hash, searched_at
    session.add(mark)
