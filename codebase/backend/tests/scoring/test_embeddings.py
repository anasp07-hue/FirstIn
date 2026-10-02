import json
from collections.abc import Sequence

import httpx
import pytest
from sqlmodel import Session, select

from app.config import ScoringConfig
from app.models import Embedding, MatchScore
from app.scoring.embeddings import (
    EmbeddingError,
    OllamaEmbedder,
    cosine,
    document_text,
    embed_cached,
    semantic_score,
)
from app.scoring.service import describe_run, score_jobs
from tests.scoring.helpers import NOW, make_ctx, make_job

VOCAB = ["python", "sql", "docker", "kafka", "go", "design"]


class FakeEmbedder:
    """Bag-of-words counts over a tiny vocabulary: deterministic, no Ollama."""

    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        self.calls.append(list(texts))
        return [[float(t.lower().count(w)) for w in VOCAB] for t in texts]


class DownEmbedder:
    def embed(self, texts: Sequence[str]) -> list[list[float]]:
        raise EmbeddingError("Ollama isn't running (start it with `ollama serve`)")


def test_cosine_and_rescale() -> None:
    assert cosine([1, 0], [1, 0]) == pytest.approx(1)
    assert cosine([1, 0], [0, 1]) == 0
    assert cosine([0, 0], [1, 1]) == 0  # no direction: don't divide by zero
    assert semantic_score([1, 0], [1, 0], 0.4, 0.8) == 1  # above the ceiling clamps
    assert semantic_score([1, 0], [0, 1], 0.4, 0.8) == 0  # below the floor clamps
    # cosine 0.6 sits halfway between floor 0.4 and ceiling 0.8
    assert semantic_score([0.6, 0.8], [1, 0], 0.4, 0.8) == pytest.approx(0.5)


def test_cache_only_embeds_what_is_missing(session: Session) -> None:
    fake = FakeEmbedder()
    first = embed_cached(session, fake, "m", ["python", "sql", "python"])
    assert fake.calls == [["python", "sql"]]  # duplicates are embedded once
    assert first[0] == first[2]
    again = embed_cached(session, fake, "m", ["sql", "python", "docker"])
    assert fake.calls[1] == ["docker"]
    assert again[0] == first[1]
    assert len(session.exec(select(Embedding)).all()) == 3


def test_a_different_model_misses_the_cache(session: Session) -> None:
    fake = FakeEmbedder()
    embed_cached(session, fake, "a", ["python"])
    embed_cached(session, fake, "b", ["python"])
    assert len(fake.calls) == 2


def test_long_job_text_is_truncated() -> None:
    assert len(document_text("T", "C", "x" * 50_000)) < 6100


def add_job(session: Session, key: str, description: str) -> None:
    session.add(make_job(id=None, canonical_key=key, description=description))
    session.commit()


def only_score(session: Session, job_id: int = 1) -> MatchScore:
    return session.exec(select(MatchScore).where(MatchScore.job_id == job_id)).one()


def test_semantic_component_is_stored_and_rescored_once_cached(session: Session) -> None:
    add_job(session, "a", "python sql docker")
    fake = FakeEmbedder()
    ctx = make_ctx(embedder=fake)
    run = score_jobs(session, ctx, now=NOW)
    assert run.embedding_problem is None
    stored = only_score(session)
    assert stored.semantic is not None and 0 <= stored.semantic <= 1
    assert "semantic" in stored.explanation_json["weights_used"]

    calls_before = len(fake.calls)
    score_jobs(session, ctx, force=True, now=NOW)  # recomputed, but every vector is cached
    assert len(fake.calls) == calls_before


def test_scoring_continues_without_ollama(session: Session) -> None:
    add_job(session, "a", "Requirements:\n- Python, SQL")
    run = score_jobs(session, make_ctx(embedder=DownEmbedder()), now=NOW)
    assert run.scored == 1
    assert run.embedding_problem and "ollama serve" in describe_run(run)
    stored = only_score(session)
    assert stored.semantic is None
    assert "semantic" not in stored.explanation_json["weights_used"]


def test_scores_made_without_embeddings_are_redone_when_they_work(session: Session) -> None:
    add_job(session, "a", "Requirements:\n- Python, SQL")
    score_jobs(session, make_ctx(embedder=DownEmbedder()), now=NOW)
    run = score_jobs(session, make_ctx(embedder=FakeEmbedder()), now=NOW)
    assert (run.scored, run.fresh) == (1, 0)
    assert only_score(session).semantic is not None


def test_changing_the_embed_settings_makes_scores_stale(session: Session) -> None:
    add_job(session, "a", "python")
    fake = FakeEmbedder()
    score_jobs(session, make_ctx(embedder=fake), now=NOW)
    for changed in (
        ScoringConfig(embed_model="other-model"),
        ScoringConfig(similarity_floor=0.5),
        ScoringConfig(similarity_ceiling=0.9),
    ):
        run = score_jobs(session, make_ctx(config=changed, embedder=fake), now=NOW)
        assert run.scored == 1


def test_embedding_a_resume_with_no_jobs_does_nothing(session: Session) -> None:
    fake = FakeEmbedder()
    run = score_jobs(session, make_ctx(embedder=fake), now=NOW)
    assert (run.scored, fake.calls) == (0, [])


def ollama(handler: httpx.MockTransport) -> OllamaEmbedder:
    return OllamaEmbedder("nomic-embed-text", transport=handler, sleep=lambda _: None)


def test_ollama_embedder_sends_model_and_texts() -> None:
    seen: list[dict[str, object]] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(json.loads(request.content))
        return httpx.Response(200, json={"embeddings": [[1, 2], [3, 4]]})

    assert ollama(httpx.MockTransport(handle)).embed(["a", "b"]) == [[1.0, 2.0], [3.0, 4.0]]
    assert seen == [{"model": "nomic-embed-text", "input": ["a", "b"]}]


def test_ollama_embedder_retries_server_errors() -> None:
    answers = iter([httpx.Response(503), httpx.Response(200, json={"embeddings": [[1.0]]})])
    assert ollama(httpx.MockTransport(lambda _: next(answers))).embed(["a"]) == [[1.0]]


def test_ollama_embedder_explains_failures() -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused")

    with pytest.raises(EmbeddingError, match="ollama serve"):
        ollama(httpx.MockTransport(refuse)).embed(["a"])
    with pytest.raises(EmbeddingError, match="ollama pull"):
        ollama(httpx.MockTransport(lambda _: httpx.Response(404))).embed(["a"])
    with pytest.raises(EmbeddingError, match="wrong number"):
        ollama(httpx.MockTransport(lambda _: httpx.Response(200, json={"embeddings": []}))).embed(
            ["a"]
        )
    with pytest.raises(EmbeddingError, match="HTTP 500"):
        ollama(httpx.MockTransport(lambda _: httpx.Response(500))).embed(["a"])
