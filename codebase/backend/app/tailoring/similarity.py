"""How close each resume line is in meaning to a listing (embeddings), for the ranking (ADR 0023).

Shared words miss resumes that describe products ("a digital signage system") when listings
describe skills ("distributed systems"); embeddings catch meaning without shared words.

Every vector goes through scoring's cache (the `embedding` table, keyed by text and model):
- the listing is the same text scoring embeds for the job (`document_text`), so a scored job's
  vector is already there;
- each resume line is embedded once; rescoring embeds them (app/scoring/service.py) so the guide
  page can read them without calling the model.

The guide page asks with `cached_only=True`: it reads vectors and never calls Ollama, so it stays
instant and works offline. Tailoring may embed what's missing. Any failure means {} and the
ranking uses words and skills alone.
"""

import logging

from sqlalchemy import Engine
from sqlalchemy.exc import SQLAlchemyError
from sqlmodel import Session, col, select

from app.llm.base import Embedder, LLMError
from app.models import Embedding
from app.resume.schema import MasterResume
from app.resume.units import piece_texts
from app.scoring.embeddings import _hash, cosine, document_text, embed_cached, piece_documents

log = logging.getLogger(__name__)


def piece_similarity(
    engine: Engine,
    embedder: Embedder | None,
    resume: MasterResume,
    title: str,
    company: str,
    description: str,
    *,
    cached_only: bool = False,
) -> dict[str, float]:
    """Cosine similarity of each piece with the listing, or {} without embeddings.

    `cached_only`: read the cache and never call the model; {} unless every vector is there.
    """
    if embedder is None:
        return {}
    pieces = piece_texts(resume)
    texts = [document_text(title, company, description), *piece_documents(resume)]
    try:
        with Session(engine) as session:
            if cached_only:
                vectors = _cached(session, embedder.embed_model, texts)
                if vectors is None:
                    return {}
            else:
                vectors = embed_cached(session, embedder, texts)
    except (LLMError, SQLAlchemyError) as error:
        log.info("ranking without embeddings: %s", error)
        return {}
    listing, rest = vectors[0], vectors[1:]
    return {ref: cosine(listing, vector) for ref, vector in zip(pieces, rest, strict=True)}


def _cached(session: Session, model: str, texts: list[str]) -> list[list[float]] | None:
    hashes = [_hash(text) for text in texts]
    rows = session.exec(
        select(Embedding).where(Embedding.model == model, col(Embedding.content_hash).in_(hashes))
    )
    known = {row.content_hash: row.vector for row in rows}
    if any(h not in known for h in hashes):
        return None
    return [known[h] for h in hashes]
