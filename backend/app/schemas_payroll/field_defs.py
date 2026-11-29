"""Salary field definition request and response schemas.

Field definitions are system-wide (spec 4.9, 5.7). The public view adds a
derived display ``format``; the definition table itself has no format column.
"""

import uuid
from datetime import datetime
from typing import Literal

from pydantic import Field, field_validator

from app.enums import SalaryFieldCalcMode, SalaryFieldCategory
from app.schemas_basic import normalize_note
from app.schemas_payroll.common import DecimalString, ReadModel, WriteModel
from app.schemas_payroll.formulas import FormulaWarningPublic

FieldFormat = Literal["money", "days", "hours", "number"]

FIELD_KEY_PATTERN = r"^[a-z][a-z0-9_]{0,63}$"
CUSTOM_CALC_MODES = frozenset(
    {
        SalaryFieldCalcMode.FORMULA,
        SalaryFieldCalcMode.IMPORT,
        SalaryFieldCalcMode.FIXED,
    }
)


class FieldDefPublic(ReadModel):
    id: uuid.UUID
    field_key: str
    label: str
    category: SalaryFieldCategory
    calc_mode: SalaryFieldCalcMode
    source_key: str | None = None
    fixed_value: str | None = None
    default_formula: str | None = None
    system_default_formula: str | None = None
    display_order: int
    visible: bool
    is_system: bool
    is_active: bool
    note: str | None = None
    format: FieldFormat
    created_at: datetime
    updated_at: datetime
    revision_no: int
    warnings: list[FormulaWarningPublic] = Field(default_factory=list)


class FieldDefsPublic(ReadModel):
    data: list[FieldDefPublic]
    count: int


class FieldDefCreate(WriteModel):
    """Custom field creation; system fields exist only through seeding."""

    field_key: str = Field(min_length=1, max_length=64, pattern=FIELD_KEY_PATTERN)
    label: str = Field(min_length=1, max_length=100)
    category: SalaryFieldCategory
    calc_mode: SalaryFieldCalcMode
    default_formula: str | None = None
    fixed_value: DecimalString | None = Field(
        default=None, max_digits=18, decimal_places=4
    )
    display_order: int | None = Field(default=None, ge=0)
    visible: bool = True
    note: str | None = Field(default=None, max_length=500)

    @field_validator("note", mode="before")
    @classmethod
    def _normalize_create_note(cls, value: object) -> object:
        return normalize_note(value)


class FieldDefUpdate(WriteModel):
    """Editable subset: identity columns are absent so 422 rejects them."""

    label: str | None = Field(default=None, min_length=1, max_length=100)
    default_formula: str | None = None
    fixed_value: DecimalString | None = Field(
        default=None, max_digits=18, decimal_places=4
    )
    display_order: int | None = Field(default=None, ge=0)
    visible: bool | None = None
    note: str | None = Field(default=None, max_length=500)
    is_active: bool | None = None
    base_revision_no: int = Field(ge=0)
    change_note: str | None = Field(default=None, max_length=500)

    @field_validator("note", "change_note", mode="before")
    @classmethod
    def _normalize_update_notes(cls, value: object) -> object:
        return normalize_note(value)

    @field_validator("label", "display_order", "visible", "is_active")
    @classmethod
    def _not_null(cls, value: object) -> object:
        # Defaults are not validated, so this only fires for an explicit null.
        if value is None:
            raise ValueError("该字段不能为空")
        return value
