"""Semantic similarity between the resume and a job (spec FR-10, Stage 4b).

An *embedding* is a list of numbers a model produces for a text so that texts with similar meaning
get similar lists. *Cosine similarity* compares two lists by the angle between them: 1 means the
same direction, about 0 unrelated. It ignores text length.

Three pieces:
- `Embedder`: the interface scoring depends on. `OllamaEmbedder` is the real one; tests use a fake.
  Stage 7 moves this under `LLMProvider.embed` (spec FR-26) without changing callers.
- `embed_cached`: a database cache keyed on (text hash, model), so unchanged texts are never
  re-embedded.
- `semantic_score`: cosine similarity rescaled to 0-1.
"""

import hashlib
import math
import time
from collections.abc import Callable, Sequence
from datetime import UTC, datetime
from typing import Protocol

import httpx
from sqlmodel import Session, col, select

from app.models import Embedding
from app.resume.schema import MasterResume

OLLAMA_URL = "http://localhost:11434"  # embeddings never leave this machine (ADR 0003)
# nomic-embed-text is trained with task prefixes. The resume is the "query", each job a "document"
# searched. The prefixes are part of the hashed text, so changing them re-embeds.
QUERY_PREFIX = "search_query: "
DOCUMENT_PREFIX = "search_document: "
# About 1,500 tokens, inside the model's 2,048-token window. Longer text is cut, not chunked.
MAX_CHARS = 6000
BATCH_SIZE = 16
LOOKUP_CHUNK = 500  # stay under SQLite's variable limit
TIMEOUT = httpx.Timeout(connect=3.0, read=120.0, write=10.0, pool=5.0)  # first call loads the model
RETRIES = 2


class EmbeddingError(Exception):
    """Embeddings aren't available; the message says why and how to fix it. Scoring carries on."""


class Embedder(Protocol):
    def embed(self, texts: Sequence[str]) -> list[list[float]]: ...


class OllamaEmbedder:
    def __init__(
        self,
        model: str,
        *,
        base_url: str = OLLAMA_URL,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.model = model
        self._client = httpx.Client(base_url=base_url, timeout=TIMEOUT, transport=transport)
        self._sleep = sleep

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        if not texts:
            return []
        body = {"model": self.model, "input": list(texts)}
        for attempt in range(RETRIES + 1):
            try:
                response = self._client.post("/api/embed", json=body)
            except httpx.ConnectError:
                raise EmbeddingError(
                    "Ollama isn't running (start it with `ollama serve`)"
                ) from None
            except httpx.TransportError as error:  # timeouts, dropped connections
                if attempt == RETRIES:
                    raise EmbeddingError(f"Ollama didn't answer: {error}") from None
            else:
                if response.status_code == 404:
                    raise EmbeddingError(
                        f"model {self.model} not found (`ollama pull {self.model}`)"
                    )
                if response.status_code < 500:
                    return self._parse(response, len(texts))
                if attempt == RETRIES:
                    raise EmbeddingError(f"Ollama failed with HTTP {response.status_code}")
            self._sleep(2.0**attempt)
        raise AssertionError("unreachable")

    @staticmethod
    def _parse(response: httpx.Response, expected: int) -> list[list[float]]:
        try:
            response.raise_for_status()
            vectors = response.json()["embeddings"]
        except (httpx.HTTPStatusError, ValueError, KeyError):
            raise EmbeddingError("Ollama sent an unexpected embeddings response") from None
        if len(vectors) != expected:
            raise EmbeddingError("Ollama returned the wrong number of embeddings")
        return [[float(x) for x in vector] for vector in vectors]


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


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def embed_cached(
    session: Session, embedder: Embedder, model: str, texts: Sequence[str]
) -> list[list[float]]:
    """One vector per text, in order. Only texts missing from the cache reach the embedder."""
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
        for content_hash, vector in zip(batch, vectors, strict=True):
            known[content_hash] = vector
            session.add(
                Embedding(
                    content_hash=content_hash,
                    model=model,
                    vector=vector,
                    created_at=datetime.now(UTC),
                )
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
