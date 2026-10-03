"""/sources/runs: what each refresh did, per source (spec FR-8)."""

from typing import Annotated

from fastapi import APIRouter, Query
from sqlmodel import col, select

from app.api.deps import SessionDep
from app.api.schemas import SourceRunOut
from app.models import SourceRun

router = APIRouter(prefix="/sources", tags=["sources"])


@router.get("/runs", summary="Source run history, newest first")
def runs(
    session: SessionDep,
    dashboard: Annotated[int | None, Query(description="Only runs of this dashboard id.")] = None,
    source: Annotated[
        str | None, Query(max_length=50, description="Only this source, e.g. greenhouse.")
    ] = None,
    only_errors: Annotated[bool, Query(description="Only runs whose fetch failed.")] = False,
    limit: Annotated[int, Query(ge=1, le=500)] = 50,
) -> list[SourceRunOut]:
    statement = select(SourceRun).order_by(col(SourceRun.id).desc()).limit(limit)
    if dashboard is not None:
        statement = statement.where(SourceRun.dashboard_id == dashboard)
    if source:
        statement = statement.where(SourceRun.source == source)
    if only_errors:
        statement = statement.where(col(SourceRun.error).is_not(None))
    return [
        SourceRunOut.model_validate(run, from_attributes=True) for run in session.exec(statement)
    ]
