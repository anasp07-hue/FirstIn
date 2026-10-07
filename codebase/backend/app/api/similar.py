"""/similar-titles: edit the related titles the LLM suggested for a keyword (Stage 7)."""

from fastapi import APIRouter

from app.api.deps import SessionDep
from app.api.schemas import SimilarTitlesOut, SimilarTitlesUpdate
from app.dashboards.similar import set_titles
from app.ingest.refresh import utc_now

router = APIRouter(prefix="/similar-titles", tags=["dashboards"])


@router.put(
    "",
    summary="Replace a keyword's similar titles",
    description=(
        "Saves your edit of the list (usually with odd suggestions removed). It applies to every "
        "dashboard with that keyword, and an edited list is never regenerated. Titles are "
        "cleaned the same way as suggestions: two to five words, at most 8."
    ),
)
def replace(body: SimilarTitlesUpdate, session: SessionDep) -> SimilarTitlesOut:
    kept = set_titles(session, body.keyword, body.titles, utc_now())
    return SimilarTitlesOut(keyword=body.keyword, titles=kept)
