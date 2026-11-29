import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, status

from app.api.deps import CurrentUser, SessionDep, payroll_access
from app.core.errors import ErrorResponse
from app.enums import PayrollGlobalParamType
from app.schemas_payroll.config import (
    ConfigRevisionPublic,
    ConfigRevisionsPublic,
    GlobalParamCreate,
    GlobalParamPublic,
    GlobalParamsPublic,
    GlobalParamUpdate,
)
from app.services.payroll import global_params as global_service

router = APIRouter(
    prefix="/payroll/global-params",
    tags=["payroll-global-params"],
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
Category = Annotated[str | None, Query(max_length=32)]


@router.get("/", response_model=GlobalParamsPublic, responses=ERROR_RESPONSES)
def read_global_params(
    session: SessionDep,
    category: Category = None,
    value_type: PayrollGlobalParamType | None = None,
    is_active: bool | None = None,
    keyword: Keyword = None,
    skip: Skip = 0,
    limit: Limit = 100,
) -> Any:
    """List system-wide parameters in display order."""
    return global_service.list_global_params(
        session,
        category=category,
        value_type=value_type,
        is_active=is_active,
        keyword=keyword,
        skip=skip,
        limit=limit,
    )


@router.post(
    "/",
    response_model=GlobalParamPublic,
    status_code=status.HTTP_201_CREATED,
    responses=ERROR_RESPONSES,
)
def create_global_param(
    session: SessionDep,
    current_user: CurrentUser,
    param_in: GlobalParamCreate,
) -> Any:
    """Create a numeric or JSON parameter with an immutable key."""
    return global_service.create_global_param(session, param_in, actor=current_user)


@router.get("/{param_id}", response_model=GlobalParamPublic, responses=ERROR_RESPONSES)
def read_global_param(session: SessionDep, param_id: uuid.UUID) -> Any:
    """Get one system-wide parameter."""
    return global_service.get_global_param(session, param_id)


@router.patch(
    "/{param_id}", response_model=GlobalParamPublic, responses=ERROR_RESPONSES
)
def update_global_param(
    session: SessionDep,
    current_user: CurrentUser,
    param_id: uuid.UUID,
    param_in: GlobalParamUpdate,
) -> Any:
    """Edit a parameter in place and append a revision."""
    return global_service.update_global_param(
        session, param_id, param_in, actor=current_user
    )


@router.get(
    "/{param_id}/revisions/",
    response_model=ConfigRevisionsPublic,
    responses=ERROR_RESPONSES,
)
def read_global_param_revisions(
    session: SessionDep,
    param_id: uuid.UUID,
    skip: Skip = 0,
    limit: Limit = 100,
) -> Any:
    """List the parameter's revisions newest first."""
    return global_service.list_global_revisions(
        session, param_id, skip=skip, limit=limit
    )


@router.get(
    "/{param_id}/revisions/{revision_id}",
    response_model=ConfigRevisionPublic,
    responses=ERROR_RESPONSES,
)
def read_global_param_revision(
    session: SessionDep,
    param_id: uuid.UUID,
    revision_id: uuid.UUID,
) -> Any:
    """Get one revision by id."""
    return global_service.get_global_revision(session, param_id, revision_id)
