"""Single payslip PDF endpoint (spec 12.3.12).

One synchronous route renders one employee's official or preview payslip. The
audit row is written inside the service for both success and failure, so every
request has exactly one ``payslip_single`` record.
"""

import uuid
from datetime import date
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Response

from app.api.deps import CurrentUser, SessionDep, payroll_access
from app.core.errors import ErrorResponse
from app.schemas_payroll.common import MONTH_PATTERN
from app.services.payroll import payslips as payslip_service
from app.services.payroll.payslips import PDF_MEDIA_TYPE, PayslipMode

router = APIRouter(
    prefix="/payroll",
    tags=["payroll-payslips"],
    dependencies=[Depends(payroll_access)],
)

ERROR_RESPONSES: dict[int | str, dict[str, Any]] = {
    404: {"model": ErrorResponse},
    409: {"model": ErrorResponse},
    422: {"model": ErrorResponse},
}

PDF_RESPONSES: dict[int | str, dict[str, Any]] = {
    **ERROR_RESPONSES,
    200: {
        "content": {PDF_MEDIA_TYPE: {"schema": {"type": "string", "format": "binary"}}},
        "description": "Single-employee payslip PDF",
    },
}

PayrollMonthQuery = Annotated[str, Query(pattern=MONTH_PATTERN)]
PayslipModeQuery = Annotated[
    PayslipMode | None,
    Query(
        description="official reads the paid snapshot; preview reads the current run"
    ),
]


def _month_start(value: str) -> date:
    return date.fromisoformat(f"{value}-01")


@router.get(
    "/payslips/{employee_id}",
    response_class=Response,
    responses=PDF_RESPONSES,
)
def read_payslip_pdf(
    session: SessionDep,
    current_user: CurrentUser,
    company_id: uuid.UUID,
    month: PayrollMonthQuery,
    employee_id: uuid.UUID,
    mode: PayslipModeQuery = None,
    calc_run_id: uuid.UUID | None = None,
) -> Response:
    """Render one official or preview payslip and write its audit row.

    ``mode`` defaults to official when a paid snapshot exists and to preview
    otherwise. A preview request may pass ``calc_run_id`` to pin the run it
    displayed; if the month's successful run has changed, the request fails
    with ``source_changed`` instead of rendering different numbers.
    """
    document = payslip_service.generate_payslip(
        session,
        company_id=company_id,
        month=_month_start(month),
        employee_id=employee_id,
        actor=current_user,
        mode=mode,
        pinned_calc_run_id=calc_run_id,
    )
    return Response(
        content=document.content,
        media_type=PDF_MEDIA_TYPE,
        headers=payslip_service.payslip_headers(document),
    )
