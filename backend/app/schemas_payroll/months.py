"""Payroll month lifecycle schemas (spec 8 and 12.3.10).

Month state is a synthetic draft until the first committed import, manual
input, or calculation creates the row. Checklist checks carry stable codes and
``pass``/``warn``/``block`` statuses; calculation runs, paid snapshots, and
month events are separate read models so the page can render failed history
without depending on the transient calculate error envelope.
"""

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import Field, field_validator
from sqlmodel import SQLModel

from app.core.errors import Blocker
from app.enums import (
    PayrollCalcRunStatus,
    PayrollCalcRunTrigger,
    PayrollImportBatchSource,
    PayrollImportBatchStatus,
    PayrollMonthEventType,
    PayrollMonthStatus,
)
from app.schemas_payroll.common import (
    ConsistencyViolationPublic,
    FormulaErrorPublic,
    MonthString,
    WriteModel,
)

AttendanceStatus = Literal["not_calculated", "missing", "unlocked", "changed", "fresh"]
AttendanceMonthState = Literal["missing", "unlocked", "locked"]
ChecklistCheckStatus = Literal["pass", "warn", "block"]
RecalcMonthOutcome = Literal["recalculated", "skipped", "failed"]


class CalcRunSummaryPublic(SQLModel):
    """Persisted run summary, including capped failure detail (spec 4.11)."""

    employee_count: int = 0
    result_count: int = 0
    totals: dict[str, str] = Field(default_factory=dict)
    negative_net_count: int = 0
    warning_count: int = 0
    warning_counts: dict[str, int] = Field(default_factory=dict)
    warnings: list[dict[str, Any]] = Field(default_factory=list)
    formula_error_count: int = 0
    violation_count: int = 0
    elapsed_ms: int = 0
    error_code: str | None = None
    message: str | None = None
    blocker_count: int = 0
    blockers: list[Blocker] = Field(default_factory=list)
    formula_errors: list[FormulaErrorPublic] = Field(default_factory=list)
    violations: list[ConsistencyViolationPublic] = Field(default_factory=list)


class PayrollAttendanceSourcePublic(SQLModel):
    """Attendance identifiers frozen on a calculation run (spec 7.7)."""

    attendance_month_id: uuid.UUID | None = None
    attendance_snapshot_id: uuid.UUID | None = None
    attendance_snapshot_version: int | None = None
    attendance_calc_run_id: uuid.UUID | None = None
    calc_version: str | None = None
    rules_version: str | None = None
    locked_at: datetime | None = None


class PayrollCalcRunPublic(SQLModel):
    id: uuid.UUID
    company_id: uuid.UUID
    payroll_month_id: uuid.UUID
    month: MonthString
    trigger: PayrollCalcRunTrigger
    status: PayrollCalcRunStatus
    config_snapshot_version: int
    input_version: int
    attendance: PayrollAttendanceSourcePublic
    started_at: datetime
    finished_at: datetime | None = None
    triggered_by: uuid.UUID | None = None
    triggered_by_name: str | None = None
    error_code: str | None = None
    error_message: str | None = None
    summary: CalcRunSummaryPublic | None = None
    config_snapshot: dict[str, Any] | None = None
    input_snapshot: dict[str, Any] | None = None


class PayrollCalcRunBriefPublic(SQLModel):
    """Compact run relation embedded in a month or a list row."""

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
    summary: CalcRunSummaryPublic | None = None


class PayrollCalcRunsPublic(SQLModel):
    data: list[PayrollCalcRunPublic]
    count: int


class PayrollMonthSnapshotBriefPublic(SQLModel):
    id: uuid.UUID
    version: int
    paid_at: datetime
    paid_by: uuid.UUID
    paid_by_name: str
    schema_version: int | None = None
    headcount: int = 0
    result_count: int = 0
    totals: dict[str, str] = Field(default_factory=dict)


class PayrollMonthSnapshotPublic(PayrollMonthSnapshotBriefPublic):
    payroll_month_id: uuid.UUID
    calc_run_id: uuid.UUID
    payload: dict[str, Any] | None = None


class PayrollMonthSnapshotsPublic(SQLModel):
    data: list[PayrollMonthSnapshotBriefPublic]
    count: int


class PayrollMonthEventPublic(SQLModel):
    id: uuid.UUID
    event: PayrollMonthEventType
    from_status: PayrollMonthStatus
    to_status: PayrollMonthStatus
    calc_run_id: uuid.UUID | None = None
    snapshot_id: uuid.UUID | None = None
    reason: str | None = None
    operator_id: uuid.UUID | None = None
    operator_name: str | None = None
    created_at: datetime


class PayrollMonthEventsPublic(SQLModel):
    data: list[PayrollMonthEventPublic]
    count: int


class PayrollMonthBatchPublic(SQLModel):
    """The active committed import batch summary shown by the month bar."""

    id: uuid.UUID
    status: PayrollImportBatchStatus
    source: PayrollImportBatchSource
    file_name: str | None = None
    source_rows: int = 0
    valid_records: int = 0
    error_records: int = 0
    warning_records: int = 0
    committed_at: datetime | None = None
    operator_name: str | None = None


class PayrollMonthCountsPublic(SQLModel):
    employee_count: int = 0
    result_count: int = 0
    negative_net_count: int = 0


class PayrollMonthPublic(SQLModel):
    company_id: uuid.UUID
    month: MonthString
    exists: bool
    status: PayrollMonthStatus
    input_version: int
    config_stale: bool = False
    config_stale_detail: dict[str, Any] | None = None
    calculated_at: datetime | None = None
    confirmed_at: datetime | None = None
    paid_at: datetime | None = None
    unlock_reason: str | None = None
    created_at: datetime | None = None
    updated_at: datetime | None = None
    latest_calc_run: PayrollCalcRunBriefPublic | None = None
    latest_success_run: PayrollCalcRunBriefPublic | None = None
    latest_snapshot: PayrollMonthSnapshotBriefPublic | None = None
    active_batch: PayrollMonthBatchPublic | None = None
    counts: PayrollMonthCountsPublic = Field(default_factory=PayrollMonthCountsPublic)
    input_stale: bool = False
    attendance_status: AttendanceStatus = "not_calculated"
    attendance_month_state: AttendanceMonthState = "missing"
    attendance_month_id: uuid.UUID | None = None
    attendance_snapshot_version: int | None = None
    attendance_locked_at: datetime | None = None
    scope_stale: bool = False
    needs_recalc: bool = False
    latest_run_failed: bool = False
    has_paid_snapshot: bool = False


class PayrollMonthsPublic(SQLModel):
    data: list[PayrollMonthPublic]
    count: int


class PayrollChecklistItemPublic(SQLModel):
    code: str
    label: str
    status: ChecklistCheckStatus
    message: str
    count: int = 0
    blockers: list[Blocker] = Field(default_factory=list)
    blocker_count: int = 0


class PayrollChecklistWarningPublic(SQLModel):
    code: str
    message: str
    count: int = 0
    employee_id: uuid.UUID | None = None
    employee_no: str | None = None
    employee_name: str | None = None
    field_key: str | None = None


class PayrollChecklistPublic(SQLModel):
    company_id: uuid.UUID
    month: MonthString
    exists: bool
    status: PayrollMonthStatus
    can_calculate: bool
    can_confirm: bool
    can_pay: bool
    checks: list[PayrollChecklistItemPublic] = Field(default_factory=list)
    warnings: list[PayrollChecklistWarningPublic] = Field(default_factory=list)


class PayrollMonthUnlock(WriteModel):
    reason: str = Field(min_length=1, max_length=500)

    @field_validator("reason")
    @classmethod
    def _reason_not_blank(cls, value: str) -> str:
        reason = value.strip()
        if not reason:
            raise ValueError("请输入解锁原因")
        return reason


class RecalculateAllRequest(WriteModel):
    company_id: uuid.UUID


class RecalcAllMonthPublic(SQLModel):
    month: MonthString
    outcome: RecalcMonthOutcome
    run_id: uuid.UUID | None = None
    error_code: str | None = None
    message: str | None = None
    hint: str | None = None


class RecalcAllPublic(SQLModel):
    company_id: uuid.UUID
    data: list[RecalcAllMonthPublic] = Field(default_factory=list)
    recalculated_count: int = 0
    skipped_count: int = 0
    failed_count: int = 0
