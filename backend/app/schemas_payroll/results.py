"""Payroll result list and detail schemas (spec 9 and 12.3.11).

The list is a pivot over dynamic field definitions: ``fields`` describes the
columns, each row carries the displayed values keyed by ``field_key``, and
``totals`` covers the whole filtered set. Paid months return the presentational
metadata frozen in the latest paid snapshot, including labels, category,
order, and visibility.
"""

import uuid
from datetime import datetime
from typing import Literal

from sqlmodel import SQLModel

from app.enums import (
    PayrollCalcRunStatus,
    PayrollCalcRunTrigger,
    PayrollMonthStatus,
    PayrollResultSource,
    SalaryFieldCalcMode,
    SalaryFieldCategory,
)
from app.schemas_payroll.common import MonthString
from app.schemas_payroll.months import PayrollMonthPublic

ResultFormat = Literal["money", "days", "hours", "number"]
ResultDataSource = Literal["current", "snapshot", "none"]
ConsistencyStatus = Literal["pass", "fail"]
DependencyKind = Literal["field", "composition"]
ResultReasonCode = Literal[
    "no_month",
    "no_successful_run",
    "input_stale",
    "attendance_missing",
    "attendance_unlocked",
    "attendance_changed",
    "scope_stale",
    "config_stale",
    "latest_run_failed",
]


class PayrollFieldMetaPublic(SQLModel):
    """One dynamic column; ``format`` is derived by the server."""

    field_key: str
    label: str
    category: SalaryFieldCategory
    calc_mode: SalaryFieldCalcMode
    source_key: str | None = None
    display_order: int
    visible: bool
    format: ResultFormat


class PayrollResultPathNodePublic(SQLModel):
    id: uuid.UUID
    code: str
    name: str


class PayrollResultAttributionPublic(SQLModel):
    """The frozen department, position, and cost-center attribution."""

    dept_id: uuid.UUID
    dept_code: str
    dept_name: str
    dept_path: list[PayrollResultPathNodePublic]
    position_id: uuid.UUID
    position_code: str
    position_name: str
    cost_org_id: uuid.UUID | None = None
    cost_org_code: str | None = None
    cost_org_name: str | None = None
    cost_org_path: list[PayrollResultPathNodePublic]
    calc_scheme_id: uuid.UUID


class PayrollResultEmployeePublic(SQLModel):
    employee_id: uuid.UUID
    employee_no: str
    employee_name: str


class PayrollResultRowPublic(SQLModel):
    result_id: uuid.UUID
    employee: PayrollResultEmployeePublic
    attribution: PayrollResultAttributionPublic
    values: dict[str, str]


class PayrollResultTotalsPublic(SQLModel):
    employee_count: int
    values: dict[str, str]


class PayrollResultReasonPublic(SQLModel):
    """A stable reason code explaining an empty or stale result list."""

    code: ResultReasonCode
    message: str


class PayrollResultsPublic(SQLModel):
    data: list[PayrollResultRowPublic]
    count: int
    fields: list[PayrollFieldMetaPublic]
    totals: PayrollResultTotalsPublic
    month: PayrollMonthPublic
    data_source: ResultDataSource
    snapshot_version: int | None = None
    reasons: list[PayrollResultReasonPublic]


class PayrollAttendanceSourcePublic(SQLModel):
    """The nine attendance values and their locked-source identifiers."""

    schema_version: int | None = None
    attendance_month_id: uuid.UUID | None = None
    attendance_snapshot_id: uuid.UUID | None = None
    attendance_snapshot_version: int | None = None
    attendance_calc_run_id: uuid.UUID | None = None
    calc_version: str | None = None
    rules_version: str | None = None
    locked_at: datetime | None = None
    values: dict[str, str]


class PayrollResultRunPublic(SQLModel):
    id: uuid.UUID
    trigger: PayrollCalcRunTrigger
    status: PayrollCalcRunStatus
    config_snapshot_version: int
    input_version: int
    started_at: datetime
    finished_at: datetime | None = None
    triggered_by_name: str | None = None
    error_code: str | None = None
    error_message: str | None = None


class PayrollResultDependencyPublic(SQLModel):
    key: str
    label: str
    kind: DependencyKind
    value: str


class PayrollResultParameterPublic(SQLModel):
    key: str
    label: str
    value: str


class PayrollResultCompositionPublic(SQLModel):
    comp_id: uuid.UUID
    comp_code: str
    comp_name: str
    version_no: int
    source_column: str
    source_label: str
    amount: str


class PayrollResultFieldPublic(SQLModel):
    field_key: str
    label: str
    category: SalaryFieldCategory
    calc_mode: SalaryFieldCalcMode
    source_key: str | None = None
    display_order: int
    visible: bool
    format: ResultFormat
    value: str
    source: PayrollResultSource
    produced_by_run_id: uuid.UUID | None = None
    formula: str | None = None
    fixed_value: str | None = None
    composition: PayrollResultCompositionPublic | None = None
    dependencies: list[PayrollResultDependencyPublic]
    parameters: list[PayrollResultParameterPublic]


class PayrollResultConsistencyPublic(SQLModel):
    check: str
    label: str
    status: ConsistencyStatus
    expected: str
    actual: str


class PayrollResultWarningPublic(SQLModel):
    code: str
    message: str
    field_key: str | None = None
    field_keys: list[str]
    calc_scheme_id: uuid.UUID | None = None


class PayrollResultDetailPublic(SQLModel):
    result_id: uuid.UUID
    month: MonthString
    month_status: PayrollMonthStatus
    data_source: Literal["current", "snapshot"]
    snapshot_version: int | None = None
    employee: PayrollResultEmployeePublic
    attribution: PayrollResultAttributionPublic
    attendance_source: PayrollAttendanceSourcePublic
    run: PayrollResultRunPublic
    fields: list[PayrollResultFieldPublic]
    consistency: list[PayrollResultConsistencyPublic]
    warnings: list[PayrollResultWarningPublic]
