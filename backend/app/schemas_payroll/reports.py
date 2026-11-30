"""Department payroll summary schemas (spec 10.4 and 12.3.13).

The report is built from the frozen department paths captured on each result,
so a department move, rename, or deletion never rewrites history. Rows are a
pre-order tree with inclusive roll-up; ``totals`` is the whole-company total.
Paid months read the latest paid snapshot; other months read the current
successful run. A month without a successful run returns an empty table plus
its status.
"""

import uuid
from datetime import datetime
from typing import Literal

from sqlmodel import SQLModel

from app.enums import PayrollMonthStatus
from app.schemas_payroll.common import MonthString

DepartmentSummaryDataSource = Literal["snapshot", "current", "none"]


class DepartmentSummaryAmountsPublic(SQLModel):
    """The five money columns shared by department rows and the total."""

    gross: str
    social_this: str
    tax: str
    paid_advance: str
    net: str


class DepartmentSummaryRowPublic(DepartmentSummaryAmountsPublic):
    dept_id: uuid.UUID
    dept_code: str
    dept_name: str
    level: int
    headcount: int


class DepartmentSummaryTotalsPublic(DepartmentSummaryAmountsPublic):
    headcount: int


class DepartmentSummaryPublic(SQLModel):
    company_id: uuid.UUID
    company_name: str
    month: MonthString
    status: PayrollMonthStatus
    needs_recalc: bool = False
    data_source: DepartmentSummaryDataSource
    snapshot_version: int | None = None
    calc_run_id: uuid.UUID | None = None
    generated_at: datetime
    data: list[DepartmentSummaryRowPublic]
    totals: DepartmentSummaryTotalsPublic
