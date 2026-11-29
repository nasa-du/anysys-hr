"""Manual monthly payroll input endpoints (spec 12.3.9).

Three routes nested under the payroll month: list in-scope employees, read one
employee's importable fields, and write manual values with identical
validation to the import pipeline.
"""

import uuid
from datetime import date
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Path, Query

from app.api.deps import CurrentUser, SessionDep, payroll_access
from app.core.errors import ErrorResponse
from app.schemas_payroll.common import MONTH_PATTERN
from app.schemas_payroll.inputs import (
    PayrollInputPublic,
    PayrollInputsPublic,
    PayrollInputUpdate,
)
from app.services.payroll import inputs as input_service

router = APIRouter(
    prefix="/payroll",
    tags=["payroll-inputs"],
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
PayrollMonthPath = Annotated[str, Path(pattern=MONTH_PATTERN)]


def _month_start(value: str) -> date:
    return date.fromisoformat(f"{value}-01")


@router.get(
    "/months/{month}/inputs/",
    response_model=PayrollInputsPublic,
    responses=ERROR_RESPONSES,
)
def read_payroll_inputs(
    session: SessionDep,
    company_id: uuid.UUID,
    month: PayrollMonthPath,
    dept_id: uuid.UUID | None = None,
    position_id: uuid.UUID | None = None,
    keyword: Keyword = None,
    skip: Skip = 0,
    limit: Limit = 100,
) -> Any:
    """List in-scope employees with their current importable values."""
    return input_service.list_inputs(
        session,
        company_id=company_id,
        month=_month_start(month),
        dept_id=dept_id,
        position_id=position_id,
        keyword=keyword,
        skip=skip,
        limit=limit,
    )


@router.get(
    "/months/{month}/inputs/{employee_id}",
    response_model=PayrollInputPublic,
    responses=ERROR_RESPONSES,
)
def read_payroll_input(
    session: SessionDep,
    company_id: uuid.UUID,
    month: PayrollMonthPath,
    employee_id: uuid.UUID,
) -> Any:
    """Return one employee's importable fields and current values."""
    return input_service.get_input(
        session,
        company_id=company_id,
        month=_month_start(month),
        employee_id=employee_id,
    )


@router.put(
    "/months/{month}/inputs/{employee_id}",
    response_model=PayrollInputPublic,
    responses=ERROR_RESPONSES,
)
def update_payroll_input(
    session: SessionDep,
    current_user: CurrentUser,
    company_id: uuid.UUID,
    month: PayrollMonthPath,
    employee_id: uuid.UUID,
    payload: PayrollInputUpdate,
) -> Any:
    """Write manual values; every successful write increments input_version."""
    return input_service.put_input(
        session,
        company_id=company_id,
        month=_month_start(month),
        employee_id=employee_id,
        payload=payload,
        actor=current_user,
    )
