import pytest
from sqlmodel import Session, select

from app.config import ScoringConfig
from app.models import Embedding, MatchScore
from app.scoring.embeddings import cosine, document_text, embed_cached, semantic_score
from app.scoring.service import describe_run, score_jobs
from tests.fakes import DownEmbedder, FakeProvider
from tests.scoring.helpers import NOW, make_ctx, make_job


def test_cosine_and_rescale() -> None:
    assert cosine([1, 0], [1, 0]) == pytest.approx(1)
    assert cosine([1, 0], [0, 1]) == 0
    assert cosine([0, 0], [1, 1]) == 0  # no direction: don't divide by zero
    assert semantic_score([1, 0], [1, 0], 0.4, 0.8) == 1  # above the ceiling clamps
    assert semantic_score([1, 0], [0, 1], 0.4, 0.8) == 0  # below the floor clamps
    # cosine 0.6 sits halfway between floor 0.4 and ceiling 0.8
    assert semantic_score([0.6, 0.8], [1, 0], 0.4, 0.8) == pytest.approx(0.5)


def test_cache_only_embeds_what_is_missing(session: Session) -> None:
    fake = FakeProvider()
    first = embed_cached(session, fake, ["python", "sql", "python"])
    assert fake.calls == [["python", "sql"]]  # duplicates are embedded once
    assert first[0] == first[2]
    again = embed_cached(session, fake, ["sql", "python", "docker"])
    assert fake.calls[1] == ["docker"]
    assert again[0] == first[1]
    assert len(session.exec(select(Embedding)).all()) == 3


def test_a_row_written_meanwhile_is_not_an_error(session: Session) -> None:
    # Tailoring and scoring may embed the same text at once: the other one's row lands between
    # this call's cache read and its write.
    class Racing(FakeProvider):
        def embed(self, texts: list[str]) -> list[list[float]]:
            vectors = super().embed(texts)
            with Session(session.get_bind()) as other:
                embed_cached(other, FakeProvider(), texts)
            return vectors

    embed_cached(session, Racing(), ["python"])
    assert len(session.exec(select(Embedding)).all()) == 1


def test_a_different_model_misses_the_cache(session: Session) -> None:
    a, b = FakeProvider(embed_model="a"), FakeProvider(embed_model="b")
    embed_cached(session, a, ["python"])
    embed_cached(session, b, ["python"])
    assert (len(a.calls), len(b.calls)) == (1, 1)


def test_long_job_text_is_truncated() -> None:
    assert len(document_text("T", "C", "x" * 50_000)) < 6100


def add_job(session: Session, key: str, description: str) -> None:
    session.add(make_job(id=None, canonical_key=key, description=description))
    session.commit()


def only_score(session: Session, job_id: int = 1) -> MatchScore:
    return session.exec(select(MatchScore).where(MatchScore.job_id == job_id)).one()


def test_semantic_component_is_stored_and_rescored_once_cached(session: Session) -> None:
    add_job(session, "a", "python sql docker")
    fake = FakeProvider()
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
    run = score_jobs(session, make_ctx(embedder=FakeProvider()), now=NOW)
    assert (run.scored, run.fresh) == (1, 0)
    assert only_score(session).semantic is not None


def test_changing_the_embed_settings_makes_scores_stale(session: Session) -> None:
    add_job(session, "a", "python")
    fake = FakeProvider()
    score_jobs(session, make_ctx(embedder=fake), now=NOW)
    for config, embedder in (
        (ScoringConfig(), FakeProvider(embed_model="other-model")),
        (ScoringConfig(similarity_floor=0.5), fake),
        (ScoringConfig(similarity_ceiling=0.9), fake),
    ):
        run = score_jobs(session, make_ctx(config=config, embedder=embedder), now=NOW)
        assert run.scored == 1


def test_embedding_a_resume_with_no_jobs_does_nothing(session: Session) -> None:
    fake = FakeProvider()
    run = score_jobs(session, make_ctx(embedder=fake), now=NOW)
    assert (run.scored, fake.calls) == (0, [])
