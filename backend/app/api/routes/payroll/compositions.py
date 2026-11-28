import uuid
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, status

from app.api.deps import CurrentUser, SessionDep, payroll_access
from app.core.errors import ErrorResponse
from app.schemas_payroll.config import (
    CompositionCreate,
    CompositionPublic,
    CompositionsPublic,
    CompositionUpdate,
    CompositionVersionCreate,
    CompositionVersionPublic,
    CompositionVersionsPublic,
    ConfigRevisionPublic,
    ConfigRevisionsPublic,
)
from app.services.payroll import compositions as composition_service

router = APIRouter(
    prefix="/payroll/compositions",
    tags=["payroll-compositions"],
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


@router.get("/", response_model=CompositionsPublic, responses=ERROR_RESPONSES)
def read_compositions(
    session: SessionDep,
    company_id: uuid.UUID,
    keyword: Keyword = None,
    is_active: bool | None = None,
    skip: Skip = 0,
    limit: Limit = 100,
) -> Any:
    """List the company's compositions ordered by code."""
    return composition_service.list_compositions(
        session,
        company_id=company_id,
        keyword=keyword,
        is_active=is_active,
        skip=skip,
        limit=limit,
    )


@router.post(
    "/",
    response_model=CompositionPublic,
    status_code=status.HTTP_201_CREATED,
    responses=ERROR_RESPONSES,
)
def create_composition(
    session: SessionDep,
    current_user: CurrentUser,
    composition_in: CompositionCreate,
) -> Any:
    """Create the identity, immutable version 1, and revision 1 atomically."""
    return composition_service.create_composition(
        session, composition_in, actor=current_user
    )


@router.get("/{comp_id}", response_model=CompositionPublic, responses=ERROR_RESPONSES)
def read_composition(session: SessionDep, comp_id: uuid.UUID) -> Any:
    """Get one composition with its current version and usage positions."""
    return composition_service.get_composition(session, comp_id)


@router.patch("/{comp_id}", response_model=CompositionPublic, responses=ERROR_RESPONSES)
def update_composition(
    session: SessionDep,
    current_user: CurrentUser,
    comp_id: uuid.UUID,
    composition_in: CompositionUpdate,
) -> Any:
    """Update identity metadata; amounts require a new version."""
    return composition_service.update_composition(
        session, comp_id, composition_in, actor=current_user
    )


@router.post(
    "/{comp_id}/versions",
    response_model=CompositionVersionPublic,
    status_code=status.HTTP_201_CREATED,
    responses=ERROR_RESPONSES,
)
def create_composition_version(
    session: SessionDep,
    current_user: CurrentUser,
    comp_id: uuid.UUID,
    version_in: CompositionVersionCreate,
) -> Any:
    """Append an immutable amount version guarded by the current version."""
    return composition_service.create_version(
        session, comp_id, version_in, actor=current_user
    )


@router.get(
    "/{comp_id}/versions/",
    response_model=CompositionVersionsPublic,
    responses=ERROR_RESPONSES,
)
def read_composition_versions(
    session: SessionDep,
    comp_id: uuid.UUID,
    skip: Skip = 0,
    limit: Limit = 100,
) -> Any:
    """List the composition's amount versions newest first."""
    return composition_service.list_versions(session, comp_id, skip=skip, limit=limit)


@router.get(
    "/{comp_id}/versions/{version_id}",
    response_model=CompositionVersionPublic,
    responses=ERROR_RESPONSES,
)
def read_composition_version(
    session: SessionDep,
    comp_id: uuid.UUID,
    version_id: uuid.UUID,
) -> Any:
    """Get one immutable amount version by id."""
    return composition_service.get_version(session, comp_id, version_id)


@router.get(
    "/{comp_id}/revisions/",
    response_model=ConfigRevisionsPublic,
    responses=ERROR_RESPONSES,
)
def read_composition_revisions(
    session: SessionDep,
    comp_id: uuid.UUID,
    skip: Skip = 0,
    limit: Limit = 100,
) -> Any:
    """List the composition's identity revisions newest first."""
    return composition_service.list_composition_revisions(
        session, comp_id, skip=skip, limit=limit
    )


@router.get(
    "/{comp_id}/revisions/{revision_id}",
    response_model=ConfigRevisionPublic,
    responses=ERROR_RESPONSES,
)
def read_composition_revision(
    session: SessionDep,
    comp_id: uuid.UUID,
    revision_id: uuid.UUID,
) -> Any:
    """Get one identity revision by id."""
    return composition_service.get_composition_revision(session, comp_id, revision_id)
