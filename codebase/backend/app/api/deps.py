"""What the routers need, handed in by FastAPI (dependency injection).

A router asks for `session: SessionDep` instead of opening the database itself. In production
the engine and config come from the app's state; a test builds the app with a throwaway database
and overrides `get_refresher` / `get_scorer` with fakes, so no test touches the network or Ollama.
The LLM provider is built once at startup (app/main.py) and handed out by `get_llm`.
"""

import logging
import threading
from collections.abc import Callable, Iterator
from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy import Engine
from sqlmodel import Session

from app.config import AppConfig, ConfigError, load_companies, load_keyword_groups
from app.dashboards.similar import SimilarTitleFinder
from app.ingest.board_cache import board_cache
from app.ingest.job_type_llm import JobTypeClassifier
from app.ingest.refresh import RefreshReport, refresh_dashboard
from app.ingest.run import build_sources
from app.llm import LLMProvider
from app.resume.errors import ResumeError
from app.resume.loader import load_resume
from app.scoring.context import ScoringContext, resume_digest
from app.scoring.service import load_context, score_all
from app.settings import load_env_settings
from app.sources.http import PoliteHttp, host_intervals, make_client
from app.sources.keys import SourceKeys

log = logging.getLogger(__name__)
_scoring_lock = threading.Lock()  # one scoring pass at a time
# One generation at a time across Explain more and tailoring: the local model answers one request
# at a time anyway, and a second click would only queue minutes of work behind the first.
model_lock = threading.Lock()
MODEL_BUSY = "the local model is busy with another request (Explain more or a tailoring)"

# refresh(dashboard_id) -> what happened. Raises ConfigError if the config can't be read.
Refresher = Callable[[int], RefreshReport]
# score() -> None when jobs were scored, else a sentence saying why they weren't.
Scorer = Callable[[], str | None]


def get_engine(request: Request) -> Engine:
    engine: Engine = request.app.state.engine
    return engine


def get_config(request: Request) -> AppConfig:
    config: AppConfig = request.app.state.config
    return config


def get_llm(request: Request) -> LLMProvider:
    llm: LLMProvider = request.app.state.llm
    return llm


EngineDep = Annotated[Engine, Depends(get_engine)]
ConfigDep = Annotated[AppConfig, Depends(get_config)]
LLMDep = Annotated[LLMProvider, Depends(get_llm)]


def get_session(engine: EngineDep) -> Iterator[Session]:
    with Session(engine) as session:
        yield session


SessionDep = Annotated[Session, Depends(get_session)]


UNREADABLE = "the resume or config couldn't be read (run `python -m app.resume check` for details)"


def context_or_none(config: AppConfig, llm: LLMProvider) -> ScoringContext | None:
    """None if the resume or config can't be read. Their errors name file paths and can quote
    resume values, so they go to the server log, never into a response."""
    try:
        return load_context(config, llm)
    except (ConfigError, ResumeError):
        log.exception("resume or config can't be read")
        return None


def get_refresher(engine: EngineDep, config: ConfigDep, llm: LLMDep) -> Refresher:
    def refresh(dashboard_id: int) -> RefreshReport:
        companies = load_companies(config)
        groups = load_keyword_groups(config)
        classify = JobTypeClassifier(engine, llm)
        similar = SimilarTitleFinder(engine, llm)
        keys = SourceKeys.from_settings(load_env_settings())
        with make_client() as client:
            http = PoliteHttp(
                client,
                secrets=keys.secrets(),
                host_intervals=host_intervals(bool(keys.muse_api_key)),
            )
            sources = build_sources(
                companies, http, config.sources, keys, config.search.max_age_days
            )
            report = refresh_dashboard(
                engine,
                dashboard_id,
                sources,
                groups,
                config.search,
                classify=classify,
                similar=similar,
                secrets=keys.secrets(),
                search_overlap_days=config.sources.search_overlap_days,
                cache=board_cache(config),
            )
        for helper in (classify, similar):
            if helper.problem:  # the jobs are still saved, with keyword groups and rules only
                log.warning("LLM skipped during refresh: %s", helper.problem)
        return report

    return refresh


def get_scorer(engine: EngineDep, config: ConfigDep, llm: LLMDep) -> Scorer:
    def score() -> str | None:
        # Not blocking: a second pass would repeat the embedding work, and waiting would hold a
        # server thread for as long as the first one takes. The first pass scores every stale job.
        if not _scoring_lock.acquire(blocking=False):
            return "scoring is already running; new jobs will be scored by that pass"
        try:
            ctx = context_or_none(config, llm)
            if ctx is None:
                return f"not scored: {UNREADABLE}"
            run = score_all(engine, ctx)
        finally:
            _scoring_lock.release()
        if run.embedding_problem:
            log.warning("scored without embeddings: %s", run.embedding_problem)
            return "scored without embeddings (is Ollama running?)"
        return None

    return score


def current_resume_version(config: AppConfig) -> str | None:
    """The master resume's digest, to tell whether a saved version was made from it. Reads only
    the resume (not the skills dictionary). None if it can't be read (logged, as above)."""
    try:
        return resume_digest(load_resume(config.resume_path))
    except ResumeError:
        log.exception("resume can't be read")
        return None


def scoring_context_or_503(config: AppConfig, llm: LLMProvider) -> ScoringContext:
    """The resume and skills dictionary, read now so edits show up without a restart."""
    ctx = context_or_none(config, llm)
    if ctx is None:
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, UNREADABLE)
    return ctx


RefresherDep = Annotated[Refresher, Depends(get_refresher)]
ScorerDep = Annotated[Scorer, Depends(get_scorer)]
