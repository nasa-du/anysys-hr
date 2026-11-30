"""Asynchronous batch export schemas and the unified export audit view.

A batch job records exactly one data source: the paid snapshot id+version for
official payslips, or the pinned current successful run id+creation status for
preview. A selection is either the payroll-list filter (department including
descendants through frozen paths, position, keyword) or an explicit employee
subset; the two are mutually exclusive. The list endpoint is the export audit
list, so it also includes synchronous records.
"""

import uuid
from datetime import datetime
from typing import Any, Literal

from pydantic import Field, model_validator
from sqlmodel import SQLModel

from app.enums import PayrollExportStatus, PayrollExportType, PayrollMonthStatus
from app.schemas_payroll.common import MonthString, WriteModel

BatchExportType = Literal["payslip_zip", "payslip_merged"]
ExportMode = Literal["official", "preview"]
ExportSourceKind = Literal["snapshot", "calc_run", "none"]


class ExportFilter(WriteModel):
    """The subset of the payroll-list filter that batch selection supports."""

    dept_id: uuid.UUID | None = None
    position_id: uuid.UUID | None = None
    keyword: str | None = Field(default=None, max_length=100)


class ExportJobCreate(WriteModel):
    company_id: uuid.UUID
    month: MonthString
    export_type: BatchExportType
    mode: ExportMode
    filter: ExportFilter | None = None
    employee_ids: list[uuid.UUID] | None = None

    @model_validator(mode="after")
    def _selection_is_exclusive(self) -> ExportJobCreate:
        if self.filter is not None and self.employee_ids is not None:
            raise ValueError("筛选条件与员工清单不能同时提供")
        return self


class ExportSourcePublic(SQLModel):
    kind: ExportSourceKind
    snapshot_id: uuid.UUID | None = None
    snapshot_version: int | None = None
    calc_run_id: uuid.UUID | None = None
    month_status_at_creation: PayrollMonthStatus | None = None


class ExportJobPublic(SQLModel):
    id: uuid.UUID
    company_id: uuid.UUID
    month: MonthString
    export_type: PayrollExportType
    format: str
    mode: ExportMode | None = None
    source: ExportSourcePublic
    filter: dict[str, Any] | None = None
    filter_hash: str | None = None
    employee_count: int
    status: PayrollExportStatus
    progress_done: int
    progress_total: int
    error_code: str | None = None
    error_message: str | None = None
    created_at: datetime
    started_at: datetime | None = None
    finished_at: datetime | None = None
    artifact_available: bool = False
    artifact_size: int | None = None
    expires_at: datetime | None = None
    artifact_deleted_at: datetime | None = None
    operator_id: uuid.UUID | None = None
    operator_name: str | None = None
    template_version: str | None = None
    download_count: int
    last_downloaded_by: uuid.UUID | None = None
    last_downloaded_by_name: str | None = None
    last_downloaded_at: datetime | None = None


class ExportJobsPublic(SQLModel):
    data: list[ExportJobPublic]
    count: int
