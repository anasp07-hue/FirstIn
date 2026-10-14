"""Semantic similarity between the resume and a job (spec FR-10, Stage 4b).

An *embedding* is a list of numbers a model produces for a text so that texts with similar meaning
get similar lists. *Cosine similarity* compares two lists by the angle between them: 1 means the
same direction, about 0 unrelated. It ignores text length.

Three pieces:
- `Embedder` (in app/llm): the interface scoring depends on. The caller hands one in: the local
  Ollama provider normally, a fake in tests (ADR 0015).
- `embed_cached`: a database cache keyed on (text hash, model), so unchanged texts are never
  re-embedded.
- `semantic_score`: cosine similarity rescaled to 0-1.
"""

import hashlib
import math
from collections.abc import Sequence
from datetime import UTC, datetime

from sqlalchemy.dialects.sqlite import insert
from sqlmodel import Session, col, select

from app.llm.base import Embedder
from app.models import Embedding
from app.resume.schema import MasterResume
from app.resume.units import piece_texts

# nomic-embed-text is trained with task prefixes. The resume is the "query", each job a "document"
# searched. The prefixes are part of the hashed text, so changing them re-embeds.
QUERY_PREFIX = "search_query: "
DOCUMENT_PREFIX = "search_document: "
# About 1,500 tokens, inside the model's 2,048-token window. Longer text is cut, not chunked.
MAX_CHARS = 6000
BATCH_SIZE = 16
LOOKUP_CHUNK = 500  # stay under SQLite's variable limit


def resume_text(resume: MasterResume) -> str:
    """What the resume says about your work, as plain text for the embedding model."""
    parts = [resume.summary or ""]
    for job in resume.experience:
        parts.append(f"{job.title} at {job.company}. " + " ".join(job.bullets))
    for project in resume.projects:
        parts.append(f"Project {project.name}. " + " ".join(project.bullets))
    for category, names in resume.skills.items():
        parts.append(f"{category}: {', '.join(names)}")
    return "\n".join(part for part in parts if part)


def query_text(text: str) -> str:
    return QUERY_PREFIX + text[:MAX_CHARS]


def document_text(title: str, company: str, description: str) -> str:
    return DOCUMENT_PREFIX + f"{title} at {company}\n{description}"[:MAX_CHARS]


def piece_documents(resume: MasterResume) -> list[str]:
    """Each resume line (app/resume/units.py `piece_texts`) as embedded for the tailoring ranking:
    a "document", compared with the job's own document vector (ADR 0023)."""
    return [DOCUMENT_PREFIX + text for text in piece_texts(resume).values()]


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def embed_cached(session: Session, embedder: Embedder, texts: Sequence[str]) -> list[list[float]]:
    """One vector per text, in order. Only texts missing from the cache reach the embedder.

    The cache key is the embedder's own `embed_model`, so it always matches the model called.
    Call it with no uncommitted writes in `session`: the embedder logs each call in its own
    session, and SQLite lets only one connection write at a time (ADR 0015).
    """
    model = embedder.embed_model
    hashes = [_hash(text) for text in texts]
    known: dict[str, list[float]] = {}
    for start in range(0, len(hashes), LOOKUP_CHUNK):
        chunk = hashes[start : start + LOOKUP_CHUNK]
        rows = session.exec(
            select(Embedding).where(
                Embedding.model == model, col(Embedding.content_hash).in_(chunk)
            )
        )
        known.update({row.content_hash: row.vector for row in rows})
    missing = list(dict.fromkeys(h for h in hashes if h not in known))  # distinct, in order
    by_hash = dict(zip(hashes, texts, strict=True))
    for start in range(0, len(missing), BATCH_SIZE):
        batch = missing[start : start + BATCH_SIZE]
        vectors = embedder.embed([by_hash[h] for h in batch])
        rows = []
        for content_hash, vector in zip(batch, vectors, strict=True):
            known[content_hash] = vector
            rows.append(
                {
                    "content_hash": content_hash,
                    "model": model,
                    "vector": vector,
                    "created_at": datetime.now(UTC),
                }
            )
        # Tailoring and scoring can embed the same text at once (they hold different locks):
        # the second insert of a (hash, model) row is skipped, not an error.
        session.exec(
            insert(Embedding)
            .values(rows)
            .on_conflict_do_nothing(index_elements=["content_hash", "model"])
        )
        session.commit()  # keep finished batches if a later one fails
    return [known[h] for h in hashes]


def cosine(a: Sequence[float], b: Sequence[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    norm = math.sqrt(sum(x * x for x in a)) * math.sqrt(sum(y * y for y in b))
    return dot / norm if norm else 0.0


def semantic_score(a: Sequence[float], b: Sequence[float], floor: float, ceiling: float) -> float:
    """Cosine similarity rescaled so `floor` -> 0 and `ceiling` -> 1 (clamped).

    Raw cosine for text pairs from this model sits in a narrow band; without the rescale every
    job would score about the same.
    """
    return min(1.0, max(0.0, (cosine(a, b) - floor) / (ceiling - floor)))
