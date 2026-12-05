"""The FastAPI app: wires the routers, CORS, and the database together."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import Engine
from starlette.middleware.base import RequestResponseEndpoint
from starlette.middleware.trustedhost import TrustedHostMiddleware

from app.api import dashboards, jobs, resumes, scores, similar, sources, stats, tailoring
from app.config import AppConfig, load_config
from app.db import open_database
from app.llm import LLMProvider, build_provider
from app.llm.calls import DbCallLog
from app.settings import load_env_settings

# The Next.js dev server. The browser blocks a page from calling another origin unless that
# origin answers with CORS headers, so the API names the one origin it trusts.
FRONTEND_ORIGINS = ["http://localhost:3000", "http://127.0.0.1:3000"]
# CORS only stops a page from *reading* a response; the browser still sends the request. So the
# API also refuses requests addressed to any other hostname (DNS rebinding makes a hostile site's
# name point at 127.0.0.1) and state-changing requests from any other origin.
ALLOWED_HOSTS = ["localhost", "127.0.0.1"]
SAFE_METHODS = {"GET", "HEAD", "OPTIONS"}

DESCRIPTION = """
Local API for auto-job. It reads and writes your own database; it never applies to a job.

* **Lists** (`GET /jobs`, `/dashboards`) return pages or arrays of summaries.
* **Errors** are `{"detail": "..."}` with 404 (unknown id), 409 (name taken or already running),
  422 (bad input) or 503 (the resume, config or model is unavailable).
* **Dates** are ISO 8601 in UTC.
"""


def create_app(
    engine: Engine | None = None,
    config: AppConfig | None = None,
    llm: LLMProvider | None = None,
) -> FastAPI:
    """Build the app. Tests pass an engine, config and provider; otherwise startup builds them."""

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        if not hasattr(app.state, "config"):
            app.state.config = load_config()
        if not hasattr(app.state, "engine"):
            app.state.engine = open_database(app.state.config.database_path)
        if not hasattr(app.state, "llm"):
            # .env is read here, once: restart the API after changing the model names.
            app.state.llm = build_provider(load_env_settings(), DbCallLog(app.state.engine))
        yield

    app = FastAPI(title="auto-job", version="0.8.0", description=DESCRIPTION, lifespan=lifespan)
    if config is not None:
        app.state.config = config
    if engine is not None:
        app.state.engine = engine
    if llm is not None:
        app.state.llm = llm

    @app.middleware("http")
    async def reject_foreign_origins(
        request: Request, call_next: RequestResponseEndpoint
    ) -> Response:
        origin = request.headers.get("origin")
        if (
            request.method not in SAFE_METHODS
            and origin is not None
            and origin not in FRONTEND_ORIGINS
        ):
            return JSONResponse({"detail": "origin not allowed"}, status_code=403)
        return await call_next(request)

    app.add_middleware(TrustedHostMiddleware, allowed_hosts=ALLOWED_HOSTS)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=FRONTEND_ORIGINS,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=["Content-Type"],
    )

    @app.get("/health", tags=["health"], summary="Liveness check")
    def health() -> dict[str, str]:
        """The server is up and answering requests."""
        return {"status": "ok"}

    for module in (dashboards, jobs, resumes, scores, similar, sources, stats, tailoring):
        app.include_router(module.router)
    return app


app = create_app()
