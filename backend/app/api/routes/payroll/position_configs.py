import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query

from app.api.deps import CurrentUser, SessionDep, payroll_access
from app.core.errors import ErrorResponse
from app.models import Message
from app.schemas_payroll.config import ConfigRevisionPublic, ConfigRevisionsPublic
from app.schemas_payroll.position_configs import (
    PositionConfigPublic,
    PositionConfigsPublic,
    PositionConfigUpsert,
)
from app.services.payroll import position_configs as position_config_service

router = APIRouter(
    prefix="/payroll/position-configs",
    tags=["payroll-position-configs"],
    dependencies=[Depends(payroll_access)],
)

ERROR_RESPONSES: dict[int | str, dict[str, Any]] = {
    404: {"model": ErrorResponse},
    409: {"model": ErrorResponse},
    422: {"model": ErrorResponse},
}

Skip = Annotated[int, Query(ge=0)]
Limit = Annotated[int, Query(ge=1, le=500)]
Keyword = Annotated[str | None, Query(max_length=100)]


@router.get("/", response_model=PositionConfigsPublic, responses=ERROR_RESPONSES)
def read_position_configs(
    session: SessionDep,
    company_id: uuid.UUID,
    keyword: Keyword = None,
    configured: bool | None = None,
    position_is_active: bool | None = None,
    skip: Skip = 0,
    limit: Limit = 100,
) -> Any:
    """List every position left-joined with its payroll assembly."""
    return position_config_service.list_position_configs(
        session,
        company_id=company_id,
        keyword=keyword,
        configured=configured,
        position_is_active=position_is_active,
        skip=skip,
        limit=limit,
    )


@router.get(
    "/{position_id}",
    response_model=PositionConfigPublic,
    responses=ERROR_RESPONSES,
)
def read_position_config(session: SessionDep, position_id: uuid.UUID) -> Any:
    """Get one position's assembly; unconfigured positions return nulls."""
    return position_config_service.get_position_config(session, position_id)


@router.put(
    "/{position_id}",
    response_model=PositionConfigPublic,
    responses=ERROR_RESPONSES,
)
def upsert_position_config(
    session: SessionDep,
    current_user: CurrentUser,
    position_id: uuid.UUID,
    payload: PositionConfigUpsert,
) -> Any:
    """Create or replace a position's assembly with optimistic locking."""
    return position_config_service.upsert_position_config(
        session, position_id, payload, actor=current_user
    )


@router.delete(
    "/{position_id}",
    response_model=Message,
    responses=ERROR_RESPONSES,
)
def delete_position_config(session: SessionDep, position_id: uuid.UUID) -> Any:
    """Remove the assembly; revisions and payroll history are unchanged."""
    return position_config_service.delete_position_config(session, position_id)


@router.get(
    "/{position_id}/revisions/",
    response_model=ConfigRevisionsPublic,
    responses=ERROR_RESPONSES,
)
def read_position_config_revisions(
    session: SessionDep,
    position_id: uuid.UUID,
    skip: Skip = 0,
    limit: Limit = 100,
) -> Any:
    """List the position's assembly revisions newest first."""
    return position_config_service.list_position_config_revisions(
        session, position_id, skip=skip, limit=limit
    )


@router.get(
    "/{position_id}/revisions/{revision_id}",
    response_model=ConfigRevisionPublic,
    responses=ERROR_RESPONSES,
)
def read_position_config_revision(
    session: SessionDep,
    position_id: uuid.UUID,
    revision_id: uuid.UUID,
) -> Any:
    """Get one assembly revision by id, scoped to the position."""
    return position_config_service.get_position_config_revision(
        session, position_id, revision_id
    )
