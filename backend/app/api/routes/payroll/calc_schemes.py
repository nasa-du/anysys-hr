import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, status

from app.api.deps import CurrentUser, SessionDep, payroll_access
from app.core.errors import ErrorResponse
from app.schemas_payroll.calc_schemes import (
    CalcSchemeCreate,
    CalcSchemeFormulasPublic,
    CalcSchemeFormulasUpdate,
    CalcSchemePublic,
    CalcSchemesPublic,
    CalcSchemeUpdate,
)
from app.schemas_payroll.config import (
    ConfigRevisionPublic,
    ConfigRevisionsPublic,
)
from app.services.payroll import calc_schemes as scheme_service

router = APIRouter(
    prefix="/payroll/calc-schemes",
    tags=["payroll-calc-schemes"],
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


@router.get("/", response_model=CalcSchemesPublic, responses=ERROR_RESPONSES)
def read_calc_schemes(
    session: SessionDep,
    company_id: uuid.UUID,
    keyword: Keyword = None,
    is_active: bool | None = None,
    skip: Skip = 0,
    limit: Limit = 100,
) -> Any:
    """List the company's calculation schemes ordered by code."""
    return scheme_service.list_calc_schemes(
        session,
        company_id=company_id,
        keyword=keyword,
        is_active=is_active,
        skip=skip,
        limit=limit,
    )


@router.post(
    "/",
    response_model=CalcSchemePublic,
    status_code=status.HTTP_201_CREATED,
    responses=ERROR_RESPONSES,
)
def create_calc_scheme(
    session: SessionDep,
    current_user: CurrentUser,
    scheme_in: CalcSchemeCreate,
) -> Any:
    """Create a scheme and its first aggregate revision."""
    return scheme_service.create_calc_scheme(session, scheme_in, actor=current_user)


@router.get("/{scheme_id}", response_model=CalcSchemePublic, responses=ERROR_RESPONSES)
def read_calc_scheme(session: SessionDep, scheme_id: uuid.UUID) -> Any:
    """Get one scheme with revision, override, and usage counts."""
    return scheme_service.get_calc_scheme(session, scheme_id)


@router.patch(
    "/{scheme_id}", response_model=CalcSchemePublic, responses=ERROR_RESPONSES
)
def update_calc_scheme(
    session: SessionDep,
    current_user: CurrentUser,
    scheme_id: uuid.UUID,
    scheme_in: CalcSchemeUpdate,
) -> Any:
    """Edit scheme metadata in place and append a revision."""
    return scheme_service.update_calc_scheme(
        session, scheme_id, scheme_in, actor=current_user
    )


@router.get(
    "/{scheme_id}/formulas/",
    response_model=CalcSchemeFormulasPublic,
    responses=ERROR_RESPONSES,
)
def read_calc_scheme_formulas(session: SessionDep, scheme_id: uuid.UUID) -> Any:
    """Return overrides and the effective formula set with dependencies."""
    return scheme_service.get_calc_scheme_formulas(session, scheme_id)


@router.put(
    "/{scheme_id}/formulas/",
    response_model=CalcSchemeFormulasPublic,
    responses=ERROR_RESPONSES,
)
def replace_calc_scheme_formulas(
    session: SessionDep,
    current_user: CurrentUser,
    scheme_id: uuid.UUID,
    formulas_in: CalcSchemeFormulasUpdate,
) -> Any:
    """Replace the full override set; omission deletes an override."""
    return scheme_service.replace_calc_scheme_formulas(
        session, scheme_id, formulas_in, actor=current_user
    )


@router.get(
    "/{scheme_id}/revisions/",
    response_model=ConfigRevisionsPublic,
    responses=ERROR_RESPONSES,
)
def read_calc_scheme_revisions(
    session: SessionDep,
    scheme_id: uuid.UUID,
    skip: Skip = 0,
    limit: Limit = 100,
) -> Any:
    """List the scheme's revisions newest first."""
    return scheme_service.list_calc_scheme_revisions(
        session, scheme_id, skip=skip, limit=limit
    )


@router.get(
    "/{scheme_id}/revisions/{revision_id}",
    response_model=ConfigRevisionPublic,
    responses=ERROR_RESPONSES,
)
def read_calc_scheme_revision(
    session: SessionDep,
    scheme_id: uuid.UUID,
    revision_id: uuid.UUID,
) -> Any:
    """Get one scheme revision by id."""
    return scheme_service.get_calc_scheme_revision(session, scheme_id, revision_id)
