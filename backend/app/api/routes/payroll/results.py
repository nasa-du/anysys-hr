"""Payroll result list, detail, and detail-export endpoints (spec 12.3.11).

Three routes: the paginated dynamic-column list, one employee's explanatory
detail, and the synchronous payroll-detail Excel export. The export route is
declared before the dynamic employee route so ``/export.xlsx`` is never parsed
as an employee id.
"""

import uuid
from datetime import date
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Response

from app.api.deps import CurrentUser, SessionDep, payroll_access
from app.core.errors import ErrorResponse
from app.schemas_payroll.common import MONTH_PATTERN
from app.schemas_payroll.results import (
    PayrollResultDetailPublic,
    PayrollResultsPublic,
)
from app.services.payroll import results as result_service
from app.services.payroll.export_render import XLSX_MEDIA_TYPE

router = APIRouter(
    prefix="/payroll",
    tags=["payroll-results"],
    dependencies=[Depends(payroll_access)],
)

ERROR_RESPONSES: dict[int | str, dict[str, Any]] = {
    404: {"model": ErrorResponse},
    409: {"model": ErrorResponse},
    422: {"model": ErrorResponse},
}

XLSX_RESPONSES: dict[int | str, dict[str, Any]] = {
    **ERROR_RESPONSES,
    200: {
        "content": {
            XLSX_MEDIA_TYPE: {"schema": {"type": "string", "format": "binary"}}
        },
        "description": "Payroll-detail Excel workbook",
    },
}

Skip = Annotated[int, Query(ge=0)]
ResultLimit = Annotated[int, Query(ge=1, le=200)]
PayrollMonthQuery = Annotated[str, Query(pattern=MONTH_PATTERN)]
Keyword = Annotated[str | None, Query(max_length=100)]
Sort = Annotated[str | None, Query(max_length=80)]


def _month_start(value: str) -> date:
    return date.fromisoformat(f"{value}-01")


@router.get(
    "/results/",
    response_model=PayrollResultsPublic,
    responses=ERROR_RESPONSES,
)
def read_payroll_results(
    response: Response,
    session: SessionDep,
    company_id: uuid.UUID,
    month: PayrollMonthQuery,
    dept_id: uuid.UUID | None = None,
    position_id: uuid.UUID | None = None,
    cost_org_id: uuid.UUID | None = None,
    include_descendants: bool = True,
    unassigned: bool = False,
    keyword: Keyword = None,
    sort: Sort = None,
    skip: Skip = 0,
    limit: ResultLimit = 50,
) -> Any:
    """List the filtered result set with dynamic fields and whole-set totals."""
    response.headers["Cache-Control"] = "no-store"
    return result_service.list_results(
        session,
        company_id=company_id,
        month=_month_start(month),
        filters=result_service.ResultFilters(
            dept_id=dept_id,
            position_id=position_id,
            cost_org_id=cost_org_id,
            include_descendants=include_descendants,
            unassigned=unassigned,
            keyword=keyword,
            sort=sort,
        ),
        skip=skip,
        limit=limit,
    )


@router.get(
    "/results/export.xlsx",
    response_class=Response,
    responses=XLSX_RESPONSES,
)
def export_payroll_results_xlsx(
    session: SessionDep,
    current_user: CurrentUser,
    company_id: uuid.UUID,
    month: PayrollMonthQuery,
    dept_id: uuid.UUID | None = None,
    position_id: uuid.UUID | None = None,
    cost_org_id: uuid.UUID | None = None,
    include_descendants: bool = True,
    unassigned: bool = False,
    keyword: Keyword = None,
    sort: Sort = None,
) -> Response:
    """Export the filtered/sorted payroll detail and write its audit row."""
    month_start = _month_start(month)
    content = result_service.export_payroll_detail(
        session,
        company_id=company_id,
        month=month_start,
        filters=result_service.ResultFilters(
            dept_id=dept_id,
            position_id=position_id,
            cost_org_id=cost_org_id,
            include_descendants=include_descendants,
            unassigned=unassigned,
            keyword=keyword,
            sort=sort,
        ),
        actor=current_user,
    )
    return Response(
        content=content,
        media_type=XLSX_MEDIA_TYPE,
        headers=result_service.export_headers(month_start),
    )


@router.get(
    "/results/{employee_id}",
    response_model=PayrollResultDetailPublic,
    responses=ERROR_RESPONSES,
)
def read_payroll_result_detail(
    response: Response,
    session: SessionDep,
    company_id: uuid.UUID,
    month: PayrollMonthQuery,
    employee_id: uuid.UUID,
) -> Any:
    """Explain one employee's result with sources, formulas, and checks."""
    response.headers["Cache-Control"] = "no-store"
    return result_service.get_result_detail(
        session,
        company_id=company_id,
        month=_month_start(month),
        employee_id=employee_id,
    )
