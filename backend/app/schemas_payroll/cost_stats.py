"""Cost statistics schemas (spec 11 and 12.3.14).

The report is a read-only projection of one company-month's payroll results.
Its four amount columns are the system fields ``gross``, ``social_this``,
``tax``, and ``net``; ``paid_advance`` never participates. Rows carry the
frozen cost-center identity, the inclusive roll-up, and the current budget with
its three-state status. ``budget`` is null only for a deleted center, whose
current configuration no longer exists; a zero budget is 未设预算.
"""

import uuid
from datetime import datetime
from typing import Literal

from sqlmodel import SQLModel

from app.enums import PayrollMonthStatus
from app.schemas_payroll.common import MonthString
from app.schemas_payroll.results import PayrollResultPathNodePublic

CostStatsDataSource = Literal["snapshot", "current", "none"]
CostBudgetStatus = Literal["none", "normal", "warn", "over"]


class CostStatsAmountsPublic(SQLModel):
    """The four money columns shared by rows, unassigned, and company KPIs."""

    gross: str
    social_this: str
    tax: str
    net: str


class CostStatsRowPublic(CostStatsAmountsPublic):
    cost_org_id: uuid.UUID
    cost_org_code: str
    cost_org_name: str
    parent_id: uuid.UUID | None = None
    level: int
    headcount: int
    budget: str | None = None
    warn_pct: int | None = None
    execution_rate: str | None = None
    status: CostBudgetStatus
    is_active: bool
    is_deleted: bool
    budget_uncovered: bool = False


class CostStatsUnassignedPublic(CostStatsAmountsPublic):
    headcount: int


class CostStatsCompanyKpisPublic(CostStatsAmountsPublic):
    headcount: int
    budget: str | None = None
    execution_rate: str | None = None
    alert_count: int = 0
    over_count: int = 0
    warn_count: int = 0
    uncovered_root_count: int = 0


class CostStatsPublic(SQLModel):
    company_id: uuid.UUID
    company_name: str
    month: MonthString
    status: PayrollMonthStatus
    data_source: CostStatsDataSource
    # Latest paid snapshot version whenever one exists, so an unlocked paid
    # month can say "存在已发快照 vN" while showing current results.
    snapshot_version: int | None = None
    # The snapshot's payment time, present only when the report reads it.
    paid_at: datetime | None = None
    calc_run_id: uuid.UUID | None = None
    needs_recalc: bool = False
    latest_run_failed: bool = False
    config_stale: bool = False
    generated_at: datetime
    data: list[CostStatsRowPublic]
    unassigned: CostStatsUnassignedPublic | None = None
    company_kpis: CostStatsCompanyKpisPublic


class CostStatEmployeeRowPublic(CostStatsAmountsPublic):
    employee_id: uuid.UUID
    employee_no: str
    employee_name: str
    dept_code: str
    dept_name: str
    position_name: str
    cost_org_id: uuid.UUID | None = None
    cost_org_name: str | None = None
    cost_org_path: list[PayrollResultPathNodePublic]


class CostStatEmployeeTotalsPublic(CostStatsAmountsPublic):
    headcount: int


class CostStatEmployeesPublic(SQLModel):
    company_id: uuid.UUID
    month: MonthString
    status: PayrollMonthStatus
    data_source: CostStatsDataSource
    snapshot_version: int | None = None
    calc_run_id: uuid.UUID | None = None
    data: list[CostStatEmployeeRowPublic]
    count: int
    totals: CostStatEmployeeTotalsPublic
