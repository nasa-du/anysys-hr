"""Position payroll assembly schemas.

A position has at most one assembly of three company-scoped references:
compensation composition identity, calculation scheme, and workday parameter
set. Responses cover every position, so unconfigured positions are visible
with their payroll-affected headcount. Writes are full upserts guarded by a
configuration revision number; ``base_revision_no = 0`` means create.
"""

import uuid
from datetime import datetime
from typing import Any

from pydantic import Field, field_validator
from sqlmodel import SQLModel

from app.schemas_basic import normalize_note
from app.schemas_payroll.common import ReadModel
from app.schemas_payroll.config import RevisionedUpdate


class PositionConfigReferencePublic(ReadModel):
    """Uniform summary of one assembled configuration reference."""

    id: uuid.UUID
    code: str
    name: str
    is_active: bool


class PositionConfigPublic(ReadModel):
    """One position with its assembly; unconfigured positions carry nulls."""

    position_id: uuid.UUID
    position_code: str
    position_name: str
    company_id: uuid.UUID
    position_is_active: bool
    employee_count: int = Field(
        description="岗位员工数；含离职员工，薪资范围按月份判定。"
    )
    configured: bool
    composition: PositionConfigReferencePublic | None = None
    calc_scheme: PositionConfigReferencePublic | None = None
    workday_param: PositionConfigReferencePublic | None = None
    note: str | None = None
    revision_no: int = 0
    created_at: datetime | None = None
    updated_at: datetime | None = None


class PositionConfigsPublic(SQLModel):
    data: list[PositionConfigPublic]
    count: int


class PositionConfigUpsert(RevisionedUpdate):
    """Full assembly upsert; all three references are required."""

    comp_id: uuid.UUID
    calc_scheme_id: uuid.UUID
    workday_param_id: uuid.UUID
    note: str | None = Field(default=None, max_length=500)

    @field_validator("note", "change_note", mode="before")
    @classmethod
    def _normalize_assembly_notes(cls, value: Any) -> Any:
        return normalize_note(value)
