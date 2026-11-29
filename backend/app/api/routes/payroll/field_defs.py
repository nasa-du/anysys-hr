import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, status

from app.api.deps import CurrentUser, SessionDep, payroll_access
from app.core.errors import ErrorResponse
from app.enums import SalaryFieldCalcMode, SalaryFieldCategory
from app.schemas_payroll.config import (
    ConfigRevisionPublic,
    ConfigRevisionsPublic,
)
from app.schemas_payroll.field_defs import (
    FieldDefCreate,
    FieldDefPublic,
    FieldDefsPublic,
    FieldDefUpdate,
)
from app.services.payroll import field_defs as field_service

router = APIRouter(
    prefix="/payroll/field-defs",
    tags=["payroll-field-defs"],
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


@router.get("/", response_model=FieldDefsPublic, responses=ERROR_RESPONSES)
def read_field_defs(
    session: SessionDep,
    category: SalaryFieldCategory | None = None,
    calc_mode: SalaryFieldCalcMode | None = None,
    is_active: bool | None = None,
    visible: bool | None = None,
    keyword: Keyword = None,
    skip: Skip = 0,
    limit: Limit = 100,
) -> Any:
    """List global salary fields in display order with derived formats."""
    return field_service.list_field_defs(
        session,
        category=category,
        calc_mode=calc_mode,
        is_active=is_active,
        visible=visible,
        keyword=keyword,
        skip=skip,
        limit=limit,
    )


@router.post(
    "/",
    response_model=FieldDefPublic,
    status_code=status.HTTP_201_CREATED,
    responses=ERROR_RESPONSES,
)
def create_field_def(
    session: SessionDep,
    current_user: CurrentUser,
    field_in: FieldDefCreate,
) -> Any:
    """Create a custom formula, import, or fixed field."""
    return field_service.create_field_def(session, field_in, actor=current_user)


@router.get("/{field_def_id}", response_model=FieldDefPublic, responses=ERROR_RESPONSES)
def read_field_def(session: SessionDep, field_def_id: uuid.UUID) -> Any:
    """Get one field definition."""
    return field_service.get_field_def(session, field_def_id)


@router.patch(
    "/{field_def_id}", response_model=FieldDefPublic, responses=ERROR_RESPONSES
)
def update_field_def(
    session: SessionDep,
    current_user: CurrentUser,
    field_def_id: uuid.UUID,
    field_in: FieldDefUpdate,
) -> Any:
    """Edit label, formula, fixed value, order, visibility, note, or active state."""
    return field_service.update_field_def(
        session, field_def_id, field_in, actor=current_user
    )


@router.get(
    "/{field_def_id}/revisions/",
    response_model=ConfigRevisionsPublic,
    responses=ERROR_RESPONSES,
)
def read_field_def_revisions(
    session: SessionDep,
    field_def_id: uuid.UUID,
    skip: Skip = 0,
    limit: Limit = 100,
) -> Any:
    """List the field's revisions newest first."""
    return field_service.list_field_revisions(
        session, field_def_id, skip=skip, limit=limit
    )


@router.get(
    "/{field_def_id}/revisions/{revision_id}",
    response_model=ConfigRevisionPublic,
    responses=ERROR_RESPONSES,
)
def read_field_def_revision(
    session: SessionDep,
    field_def_id: uuid.UUID,
    revision_id: uuid.UUID,
) -> Any:
    """Get one field revision by id."""
    return field_service.get_field_revision(session, field_def_id, revision_id)
