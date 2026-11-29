import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, status

from app.api.deps import CurrentUser, SessionDep, payroll_access
from app.core.errors import ErrorResponse
from app.schemas_payroll.config import (
    ConfigRevisionPublic,
    ConfigRevisionsPublic,
    WorkdayParamCreate,
    WorkdayParamPublic,
    WorkdayParamsPublic,
    WorkdayParamUpdate,
)
from app.services.payroll import workday_params as workday_service

router = APIRouter(
    prefix="/payroll/workday-params",
    tags=["payroll-workday-params"],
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


@router.get("/", response_model=WorkdayParamsPublic, responses=ERROR_RESPONSES)
def read_workday_params(
    session: SessionDep,
    company_id: uuid.UUID,
    keyword: Keyword = None,
    is_active: bool | None = None,
    skip: Skip = 0,
    limit: Limit = 100,
) -> Any:
    """List the company's workday parameter sets ordered by code."""
    return workday_service.list_workday_params(
        session,
        company_id=company_id,
        keyword=keyword,
        is_active=is_active,
        skip=skip,
        limit=limit,
    )


@router.post(
    "/",
    response_model=WorkdayParamPublic,
    status_code=status.HTTP_201_CREATED,
    responses=ERROR_RESPONSES,
)
def create_workday_param(
    session: SessionDep,
    current_user: CurrentUser,
    workday_in: WorkdayParamCreate,
) -> Any:
    """Create a company-scoped parameter set with revision 1."""
    return workday_service.create_workday_param(session, workday_in, actor=current_user)


@router.get("/{param_id}", response_model=WorkdayParamPublic, responses=ERROR_RESPONSES)
def read_workday_param(session: SessionDep, param_id: uuid.UUID) -> Any:
    """Get one parameter set with its usage positions."""
    return workday_service.get_workday_param(session, param_id)


@router.patch(
    "/{param_id}", response_model=WorkdayParamPublic, responses=ERROR_RESPONSES
)
def update_workday_param(
    session: SessionDep,
    current_user: CurrentUser,
    param_id: uuid.UUID,
    workday_in: WorkdayParamUpdate,
) -> Any:
    """Edit a parameter set in place and append a revision."""
    return workday_service.update_workday_param(
        session, param_id, workday_in, actor=current_user
    )


@router.get(
    "/{param_id}/revisions/",
    response_model=ConfigRevisionsPublic,
    responses=ERROR_RESPONSES,
)
def read_workday_param_revisions(
    session: SessionDep,
    param_id: uuid.UUID,
    skip: Skip = 0,
    limit: Limit = 100,
) -> Any:
    """List the parameter set's revisions newest first."""
    return workday_service.list_workday_revisions(
        session, param_id, skip=skip, limit=limit
    )


@router.get(
    "/{param_id}/revisions/{revision_id}",
    response_model=ConfigRevisionPublic,
    responses=ERROR_RESPONSES,
)
def read_workday_param_revision(
    session: SessionDep,
    param_id: uuid.UUID,
    revision_id: uuid.UUID,
) -> Any:
    """Get one revision by id."""
    return workday_service.get_workday_revision(session, param_id, revision_id)
