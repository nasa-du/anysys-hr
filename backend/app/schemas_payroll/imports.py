"""Payroll monthly import schemas (spec 7 and 12.3.8).

A preview is a persistent 24-hour batch; the batch and its rows are the audit
record. Amounts always travel as decimal strings so no float rounding sneaks
into payroll input.

The batch/preview/commit/template response models carry a ``Payroll`` prefix
because the attendance module already owns the unprefixed names in the same
OpenAPI document; FastAPI would otherwise disambiguate both sides with long
module-qualified schema names.
"""

import uuid
from datetime import datetime
from typing import Any, Literal

from sqlmodel import SQLModel

from app.enums import (
    ImportSeverity,
    PayrollImportBatchSource,
    PayrollImportBatchStatus,
    PayrollImportRowStatus,
    PayrollMonthStatus,
)
from app.schemas_payroll.common import MonthString, ReadModel

AttendanceStatus = Literal["missing", "unlocked", "locked"]
IgnoredColumnKind = Literal["attendance", "non_importable", "unknown"]


class ImportCounts(SQLModel):
    source_rows: int
    valid_records: int
    error_records: int
    warning_records: int
    warning_counts: dict[str, int]


class ImportIssuePublic(SQLModel):
    """One row-, column-, or impact-level error or warning."""

    source_row_number: int | None = None
    column_name: str | None = None
    employee_no: str | None = None
    field_key: str | None = None
    code: str
    message: str
    severity: ImportSeverity


class ImportRowWarningPublic(SQLModel):
    code: str
    message: str
    field_key: str | None = None


class ImportSamplePublic(SQLModel):
    source_row_number: int
    employee_id: uuid.UUID | None = None
    employee_no: str | None = None
    employee_name: str | None = None
    values: dict[str, str]
    attendance_values: dict[str, str] | None = None
    status: PayrollImportRowStatus
    error_code: str | None = None
    error_message: str | None = None
    warnings: list[ImportRowWarningPublic]


class ImportIgnoredColumnPublic(SQLModel):
    column: str
    kind: IgnoredColumnKind
    field_key: str | None = None
    warning_code: str


class ImportImpactEmployeePublic(SQLModel):
    employee_id: uuid.UUID
    employee_no: str
    employee_name: str


class ImportImpactGroupPublic(SQLModel):
    count: int
    employees: list[ImportImpactEmployeePublic]


class ImportManualOverwritePublic(SQLModel):
    employee_id: uuid.UUID
    employee_no: str
    employee_name: str
    field_key: str
    field_label: str
    old_value: str
    new_value: str


class ImportManualOverwriteGroupPublic(SQLModel):
    count: int
    values: list[ImportManualOverwritePublic]


class ImportImpactPublic(SQLModel):
    """What committing the batch will change, computed at preview time."""

    added: ImportImpactGroupPublic
    changed: ImportImpactGroupPublic
    zeroed: ImportImpactGroupPublic
    missing: ImportImpactGroupPublic
    manual_overwrites: ImportManualOverwriteGroupPublic


class ImportAttendanceCoveragePublic(SQLModel):
    """Alignment between the payroll scope and the attendance month summary."""

    status: AttendanceStatus
    attendance_month_id: uuid.UUID | None = None
    snapshot_version: int | None = None
    locked_at: datetime | None = None
    summary_count: int
    missing: ImportImpactGroupPublic
    extra: ImportImpactGroupPublic
    inconsistent: ImportImpactGroupPublic


class PayrollImportBatchPublic(ReadModel):
    id: uuid.UUID
    company_id: uuid.UUID
    month: MonthString
    status: PayrollImportBatchStatus
    source: PayrollImportBatchSource
    file_name: str | None = None
    file_size: int | None = None
    file_sha256: str | None = None
    sheet_name: str | None = None
    header_row_number: int | None = None
    header_columns: list[Any]
    column_mapping: dict[str, Any]
    parser_version: str
    source_rows: int
    valid_records: int
    error_records: int
    warning_records: int
    warning_counts: dict[str, Any]
    operator_id: uuid.UUID | None = None
    operator_name: str | None = None
    created_at: datetime
    committed_at: datetime | None = None
    superseded_at: datetime | None = None
    discarded_at: datetime | None = None
    expires_at: datetime | None = None
    superseded_by_batch_id: uuid.UUID | None = None
    discard_reason: str | None = None
    payroll_month_id: uuid.UUID | None = None
    counts: ImportCounts
    can_commit: bool
    commit_blocked_reason: str | None = None
    ignored_columns: list[ImportIgnoredColumnPublic]
    samples: list[ImportSamplePublic] | None = None
    impact: ImportImpactPublic | None = None


class ImportMonthAttendanceSamplePublic(SQLModel):
    employee_id: uuid.UUID
    employee_no: str
    employee_name: str
    values: dict[str, str]


class ImportMonthContextPublic(SQLModel):
    """Month state shown by the import page without a month endpoint."""

    month: MonthString
    exists: bool
    status: PayrollMonthStatus
    input_version: int
    active_batch_id: uuid.UUID | None = None
    attendance_status: AttendanceStatus
    attendance_month_id: uuid.UUID | None = None
    attendance_snapshot_version: int | None = None
    attendance_locked_at: datetime | None = None
    attendance_summary_count: int
    attendance_sample: ImportMonthAttendanceSamplePublic | None = None


class PayrollImportBatchesPublic(SQLModel):
    data: list[PayrollImportBatchPublic]
    count: int
    month: ImportMonthContextPublic | None = None


class PayrollImportPreviewPublic(SQLModel):
    batch: PayrollImportBatchPublic
    stats: ImportCounts
    errors: list[ImportIssuePublic]
    warnings: list[ImportIssuePublic]
    error_total: int
    warning_total: int
    samples: list[ImportSamplePublic]
    impact: ImportImpactPublic
    attendance_coverage: ImportAttendanceCoveragePublic
    ignored_columns: list[ImportIgnoredColumnPublic]
    can_commit: bool
    commit_blocked_reason: str | None = None


class ImportBatchRowPublic(ReadModel):
    id: uuid.UUID
    source_row_number: int
    employee_id: uuid.UUID | None = None
    employee_no_raw: str | None = None
    employee_no: str | None = None
    employee_name: str | None = None
    values: dict[str, Any]
    status: PayrollImportRowStatus
    error_code: str | None = None
    error_message: str | None = None
    warnings: list[ImportRowWarningPublic]
    raw_row: dict[str, Any]


class ImportBatchRowsPublic(SQLModel):
    data: list[ImportBatchRowPublic]
    count: int


class PayrollImportCommitPublic(SQLModel):
    batch: PayrollImportBatchPublic
    superseded_batch_id: uuid.UUID | None = None
    month: MonthString
    input_version: int
    needs_recalc: bool


class PayrollImportMappingTemplatePublic(SQLModel):
    company_id: uuid.UUID
    column_mapping: dict[str, str]
    created_at: datetime
    updated_at: datetime
