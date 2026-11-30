"""Cost statistics and drill-down endpoints (spec 11 and 12.3.14).

Two read-only routes: the frozen cost-path tree with inclusive roll-up,
unassigned row, company KPIs, and current budgets; and the employee drill-down
for one center and its descendants. Both use the month's data source (paid
snapshot or current successful run) and never write payroll data.
"""

import uuid
from datetime import date
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Response

from app.api.deps import SessionDep, payroll_access
from app.core.errors import ErrorResponse
from app.schemas_payroll.common import MonthString
from app.schemas_payroll.cost_stats import (
    CostStatEmployeesPublic,
    CostStatsPublic,
)
from app.services.payroll import cost_stats as cost_stats_service

router = APIRouter(
    prefix="/payroll",
    tags=["payroll-cost-stats"],
    dependencies=[Depends(payroll_access)],
)

ERROR_RESPONSES: dict[int | str, dict[str, Any]] = {
    404: {"model": ErrorResponse},
    409: {"model": ErrorResponse},
    422: {"model": ErrorResponse},
}

PayrollMonthQuery = Annotated[MonthString, Query()]
Skip = Annotated[int, Query(ge=0)]
DrillLimit = Annotated[int, Query(ge=1, le=200)]


def _month_start(value: str) -> date:
    return date.fromisoformat(f"{value}-01")


@router.get(
    "/cost-stats/",
    response_model=CostStatsPublic,
    responses=ERROR_RESPONSES,
)
def read_cost_stats(
    response: Response,
    session: SessionDep,
    company_id: uuid.UUID,
    month: PayrollMonthQuery,
) -> Any:
    """Return the frozen cost tree, unassigned row, and company KPIs."""
    response.headers["Cache-Control"] = "no-store"
    return cost_stats_service.build_cost_stats(
        session, company_id=company_id, month=_month_start(month)
    )


@router.get(
    "/cost-stats/employees/",
    response_model=CostStatEmployeesPublic,
    responses=ERROR_RESPONSES,
)
def read_cost_stat_employees(
    response: Response,
    session: SessionDep,
    company_id: uuid.UUID,
    month: PayrollMonthQuery,
    cost_org_id: uuid.UUID | None = None,
    include_descendants: bool = True,
    unassigned: bool = False,
    skip: Skip = 0,
    limit: DrillLimit = 50,
) -> Any:
    """List employees behind one cost row using the frozen attribution."""
    response.headers["Cache-Control"] = "no-store"
    return cost_stats_service.list_cost_stat_employees(
        session,
        company_id=company_id,
        month=_month_start(month),
        cost_org_id=cost_org_id,
        include_descendants=include_descendants,
        unassigned=unassigned,
        skip=skip,
        limit=limit,
    )
