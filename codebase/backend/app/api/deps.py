"""What the routers need, handed in by FastAPI (dependency injection).

A router asks for `session: SessionDep` instead of opening the database itself. In production
the engine and config come from the app's state; a test builds the app with a throwaway database
and overrides `get_refresher` / `get_scorer` with fakes, so no test touches the network or Ollama.
"""

import logging
import threading
from collections.abc import Callable, Iterator
from typing import Annotated

from fastapi import Depends, Request
from sqlalchemy import Engine
from sqlmodel import Session

from app.config import AppConfig, ConfigError, load_companies, load_keyword_groups
from app.ingest.refresh import RefreshReport, refresh_dashboard
from app.ingest.run import build_sources
from app.resume.errors import ResumeError
from app.scoring.service import load_context, score_all
from app.sources.http import PoliteHttp, make_client

log = logging.getLogger(__name__)
_scoring_lock = threading.Lock()  # one scoring pass at a time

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


EngineDep = Annotated[Engine, Depends(get_engine)]
ConfigDep = Annotated[AppConfig, Depends(get_config)]


def get_session(engine: EngineDep) -> Iterator[Session]:
    with Session(engine) as session:
        yield session


SessionDep = Annotated[Session, Depends(get_session)]


def get_refresher(engine: EngineDep, config: ConfigDep) -> Refresher:
    def refresh(dashboard_id: int) -> RefreshReport:
        companies = load_companies(config)
        groups = load_keyword_groups(config)
        with make_client() as client:
            sources = build_sources(companies, PoliteHttp(client))
            return refresh_dashboard(engine, dashboard_id, sources, groups, config.search)

    return refresh


def get_scorer(engine: EngineDep, config: ConfigDep) -> Scorer:
    def score() -> str | None:
        try:
            run = score_all(engine, load_context(config))
        except (ConfigError, ResumeError) as error:
            return f"not scored: {error}"
        return (
            f"scored without embeddings: {run.embedding_problem}" if run.embedding_problem else None
        )

    return score


RefresherDep = Annotated[Refresher, Depends(get_refresher)]
ScorerDep = Annotated[Scorer, Depends(get_scorer)]
