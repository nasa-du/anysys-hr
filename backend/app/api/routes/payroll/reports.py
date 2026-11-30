"""Department summary and its Excel export (spec 10.4 and 12.3.13).

Two routes: the frozen-path tree with inclusive roll-up and whole-company
totals, and the synchronous Excel workbook with an explanation sheet. Both
read the latest paid snapshot for a paid month and the current successful run
otherwise; a month without a successful run returns an empty table plus its
status and never hides that state behind an error.
"""

import uuid
from datetime import date
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Response

from app.api.deps import CurrentUser, SessionDep, payroll_access
from app.core.errors import ErrorResponse
from app.schemas_payroll.common import MONTH_PATTERN
from app.schemas_payroll.reports import DepartmentSummaryPublic
from app.services.payroll import reports as report_service
from app.services.payroll.export_render import XLSX_MEDIA_TYPE

router = APIRouter(
    prefix="/payroll",
    tags=["payroll-reports"],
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
        "description": "Department summary Excel workbook",
    },
}

PayrollMonthQuery = Annotated[str, Query(pattern=MONTH_PATTERN)]


def _month_start(value: str) -> date:
    return date.fromisoformat(f"{value}-01")


@router.get(
    "/reports/department-summary/",
    response_model=DepartmentSummaryPublic,
    responses=ERROR_RESPONSES,
)
def read_department_summary(
    response: Response,
    session: SessionDep,
    company_id: uuid.UUID,
    month: PayrollMonthQuery,
) -> Any:
    """Return the frozen-path department tree and whole-company totals."""
    response.headers["Cache-Control"] = "no-store"
    summary, _context = report_service.build_department_summary(
        session, company_id=company_id, month=_month_start(month)
    )
    return summary


@router.get(
    "/reports/department-summary/export.xlsx",
    response_class=Response,
    responses=XLSX_RESPONSES,
)
def export_department_summary_xlsx(
    session: SessionDep,
    current_user: CurrentUser,
    company_id: uuid.UUID,
    month: PayrollMonthQuery,
) -> Response:
    """Render the summary workbook and write its audit row."""
    month_start = _month_start(month)
    content = report_service.export_department_summary(
        session,
        company_id=company_id,
        month=month_start,
        actor=current_user,
    )
    return Response(
        content=content,
        media_type=XLSX_MEDIA_TYPE,
        headers=report_service.export_headers(month_start),
    )
