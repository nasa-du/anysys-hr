"""Payroll configuration request and response schemas.

This slice covers compensation compositions, workday parameters, global
statutory parameters, and the shared configuration revision views. Decimal
fields serialize as strings; writes reject unknown fields so immutable
identifiers cannot be changed through an update payload.
"""

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from pydantic import Field, field_validator, model_validator
from sqlmodel import SQLModel

from app.enums import PayrollConfigEntityType, PayrollGlobalParamType
from app.schemas_basic import CODE_PATTERN, normalize_note
from app.schemas_payroll.common import (
    CompactDecimalString,
    DecimalString,
    ReadModel,
    WriteModel,
)
from app.services.common import normalize_code

# ``NUMERIC(14, 2)`` holds at most 12 integer digits with two decimals.
MAX_COMPOSITION_AMOUNT = Decimal("999999999999.99")

COMPOSITION_AMOUNT_KEYS: tuple[str, ...] = (
    "base_salary",
    "hightemp_subsidy",
    "performance_salary",
    "overtime_pay",
    "confidentiality_allowance",
    "social_subsidy",
    "noncompete_subsidy",
)

TOTAL_MISMATCH_MESSAGE = "工资金额合计与七项明细之和不一致"
TOTAL_OVERFLOW_MESSAGE = "工资金额合计超出允许范围"


class RevisionedUpdate(WriteModel):
    """Shared optimistic-lock envelope for configuration PATCH payloads."""

    base_revision_no: int = Field(ge=0)
    change_note: str | None = Field(default=None, max_length=500)

    def change_fields(self) -> dict[str, Any]:
        """Return the validated fields the request actually changes."""
        excluded = {"base_revision_no", "change_note"}
        return {
            name: getattr(self, name)
            for name in self.model_fields_set
            if name not in excluded
        }


class CompositionAmountFields(WriteModel):
    """The seven standard amounts plus an optional client total cross-check."""

    base_salary: DecimalString = Field(
        ge=0, le=MAX_COMPOSITION_AMOUNT, max_digits=14, decimal_places=2
    )
    hightemp_subsidy: DecimalString = Field(
        ge=0, le=MAX_COMPOSITION_AMOUNT, max_digits=14, decimal_places=2
    )
    performance_salary: DecimalString = Field(
        ge=0, le=MAX_COMPOSITION_AMOUNT, max_digits=14, decimal_places=2
    )
    overtime_pay: DecimalString = Field(
        ge=0, le=MAX_COMPOSITION_AMOUNT, max_digits=14, decimal_places=2
    )
    confidentiality_allowance: DecimalString = Field(
        ge=0, le=MAX_COMPOSITION_AMOUNT, max_digits=14, decimal_places=2
    )
    social_subsidy: DecimalString = Field(
        ge=0, le=MAX_COMPOSITION_AMOUNT, max_digits=14, decimal_places=2
    )
    noncompete_subsidy: DecimalString = Field(
        ge=0, le=MAX_COMPOSITION_AMOUNT, max_digits=14, decimal_places=2
    )
    # The server always computes the stored total. A client may send its own
    # total only so the server can cross-check the client's arithmetic.
    total_package: DecimalString | None = Field(
        default=None, ge=0, le=MAX_COMPOSITION_AMOUNT, max_digits=14, decimal_places=2
    )

    def computed_total(self) -> Decimal:
        return sum(
            (getattr(self, key) for key in COMPOSITION_AMOUNT_KEYS), Decimal("0.00")
        )

    @field_validator("total_package")
    @classmethod
    def _cross_check_total(cls, value: Decimal | None, info: Any) -> Decimal | None:
        if value is None:
            return value
        amounts = [info.data.get(key) for key in COMPOSITION_AMOUNT_KEYS]
        if any(amount is None for amount in amounts):
            return value
        if value != sum(amounts, Decimal("0.00")):
            raise ValueError(TOTAL_MISMATCH_MESSAGE)
        return value

    @model_validator(mode="after")
    def _check_computed_total_range(self) -> CompositionAmountFields:
        if self.computed_total() > MAX_COMPOSITION_AMOUNT:
            raise ValueError(TOTAL_OVERFLOW_MESSAGE)
        return self


class CompositionCreate(CompositionAmountFields):
    """Identity plus version 1, created atomically."""

    company_id: uuid.UUID
    comp_code: str = Field(min_length=1, max_length=32, pattern=CODE_PATTERN)
    comp_name: str = Field(min_length=1, max_length=100)
    is_active: bool = True
    note: str | None = Field(default=None, max_length=500)

    @field_validator("comp_code", mode="before")
    @classmethod
    def _normalize_comp_code(cls, value: Any) -> Any:
        return normalize_code(value) if isinstance(value, str) else value

    @field_validator("note", mode="before")
    @classmethod
    def _normalize_composition_note(cls, value: Any) -> Any:
        return normalize_note(value)


class CompositionUpdate(RevisionedUpdate):
    """Metadata only; amount edits append an immutable version instead."""

    comp_name: str | None = Field(default=None, min_length=1, max_length=100)
    note: str | None = Field(default=None, max_length=500)
    is_active: bool | None = None

    @field_validator("note", "change_note", mode="before")
    @classmethod
    def _normalize_update_notes(cls, value: Any) -> Any:
        return normalize_note(value)

    @field_validator("comp_name", "is_active")
    @classmethod
    def _not_null(cls, value: Any) -> Any:
        # Defaults are not validated, so this only fires for an explicit null.
        if value is None:
            raise ValueError("该字段不能为空")
        return value


class CompositionVersionCreate(CompositionAmountFields):
    """One new immutable amount version guarded by the current version number."""

    base_version_no: int = Field(ge=1)
    change_note: str | None = Field(default=None, max_length=500)

    @field_validator("change_note", mode="before")
    @classmethod
    def _normalize_change_note(cls, value: Any) -> Any:
        return normalize_note(value)


class CompositionVersionPublic(ReadModel):
    id: uuid.UUID
    comp_id: uuid.UUID
    version_no: int
    base_salary: DecimalString
    hightemp_subsidy: DecimalString
    performance_salary: DecimalString
    overtime_pay: DecimalString
    confidentiality_allowance: DecimalString
    social_subsidy: DecimalString
    noncompete_subsidy: DecimalString
    total_package: DecimalString
    change_note: str | None = None
    created_by: uuid.UUID | None = None
    created_by_name: str | None = None
    created_at: datetime


class CompositionPositionPublic(ReadModel):
    id: uuid.UUID
    position_code: str
    position_name: str
    is_active: bool


class CompositionPublic(ReadModel):
    id: uuid.UUID
    company_id: uuid.UUID
    comp_code: str
    comp_name: str
    is_active: bool
    note: str | None = None
    created_at: datetime
    updated_at: datetime
    revision_no: int
    version_count: int
    position_count: int
    positions: list[CompositionPositionPublic]
    current_version: CompositionVersionPublic


class CompositionsPublic(SQLModel):
    data: list[CompositionPublic]
    count: int


# ``NUMERIC(5, 2)`` for average pay days and ``NUMERIC(4, 2)`` for hours and
# overtime multipliers bound the accepted values; ``NUMERIC(14, 2)`` bounds the
# minimum wage.
MAX_WORKDAY_AVG_PAY_DAYS = Decimal("999.99")
MAX_WORKDAY_QUANTITY = Decimal("99.99")


class WorkdayParamCreate(WriteModel):
    """A company-scoped pricing parameter set; version 1 is not separate."""

    company_id: uuid.UUID
    workday_code: str = Field(min_length=1, max_length=32, pattern=CODE_PATTERN)
    workday_name: str = Field(min_length=1, max_length=100)
    avg_pay_days: DecimalString = Field(
        default=Decimal("21.75"),
        gt=0,
        le=MAX_WORKDAY_AVG_PAY_DAYS,
        max_digits=5,
        decimal_places=2,
    )
    work_hours: DecimalString = Field(
        gt=0, le=MAX_WORKDAY_QUANTITY, max_digits=4, decimal_places=2
    )
    ot_mult_weekday: DecimalString = Field(
        default=Decimal("1.5"),
        ge=1,
        le=MAX_WORKDAY_QUANTITY,
        max_digits=4,
        decimal_places=2,
    )
    ot_mult_weekend: DecimalString = Field(
        default=Decimal("2.0"),
        ge=1,
        le=MAX_WORKDAY_QUANTITY,
        max_digits=4,
        decimal_places=2,
    )
    ot_mult_holiday: DecimalString = Field(
        default=Decimal("3.0"),
        ge=1,
        le=MAX_WORKDAY_QUANTITY,
        max_digits=4,
        decimal_places=2,
    )
    min_wage: DecimalString = Field(
        ge=0,
        le=MAX_COMPOSITION_AMOUNT,
        max_digits=14,
        decimal_places=2,
    )
    min_wage_note: str | None = Field(default=None, max_length=500)
    is_active: bool = True
    note: str | None = Field(default=None, max_length=500)

    @field_validator("workday_code", mode="before")
    @classmethod
    def _normalize_workday_code(cls, value: Any) -> Any:
        return normalize_code(value) if isinstance(value, str) else value

    @field_validator("min_wage_note", "note", mode="before")
    @classmethod
    def _normalize_workday_notes(cls, value: Any) -> Any:
        return normalize_note(value)


class WorkdayParamUpdate(RevisionedUpdate):
    """In-place edit; the response carries the new revision number."""

    workday_name: str | None = Field(default=None, min_length=1, max_length=100)
    avg_pay_days: DecimalString | None = Field(
        default=None, gt=0, le=MAX_WORKDAY_AVG_PAY_DAYS, max_digits=5, decimal_places=2
    )
    work_hours: DecimalString | None = Field(
        default=None, gt=0, le=MAX_WORKDAY_QUANTITY, max_digits=4, decimal_places=2
    )
    ot_mult_weekday: DecimalString | None = Field(
        default=None, ge=1, le=MAX_WORKDAY_QUANTITY, max_digits=4, decimal_places=2
    )
    ot_mult_weekend: DecimalString | None = Field(
        default=None, ge=1, le=MAX_WORKDAY_QUANTITY, max_digits=4, decimal_places=2
    )
    ot_mult_holiday: DecimalString | None = Field(
        default=None, ge=1, le=MAX_WORKDAY_QUANTITY, max_digits=4, decimal_places=2
    )
    min_wage: DecimalString | None = Field(
        default=None, ge=0, le=MAX_COMPOSITION_AMOUNT, max_digits=14, decimal_places=2
    )
    min_wage_note: str | None = Field(default=None, max_length=500)
    note: str | None = Field(default=None, max_length=500)
    is_active: bool | None = None

    @field_validator("min_wage_note", "note", "change_note", mode="before")
    @classmethod
    def _normalize_update_notes(cls, value: Any) -> Any:
        return normalize_note(value)

    @field_validator(
        "workday_name",
        "avg_pay_days",
        "work_hours",
        "ot_mult_weekday",
        "ot_mult_weekend",
        "ot_mult_holiday",
        "min_wage",
        "is_active",
    )
    @classmethod
    def _not_null(cls, value: Any) -> Any:
        # Defaults are not validated, so this only fires for an explicit null.
        if value is None:
            raise ValueError("该字段不能为空")
        return value


class WorkdayParamPositionPublic(ReadModel):
    id: uuid.UUID
    position_code: str
    position_name: str
    is_active: bool


class WorkdayParamPublic(ReadModel):
    id: uuid.UUID
    company_id: uuid.UUID
    workday_code: str
    workday_name: str
    avg_pay_days: DecimalString
    work_hours: DecimalString
    ot_mult_weekday: DecimalString
    ot_mult_weekend: DecimalString
    ot_mult_holiday: DecimalString
    min_wage: DecimalString
    min_wage_note: str | None = None
    is_active: bool
    note: str | None = None
    created_at: datetime
    updated_at: datetime
    revision_no: int
    position_count: int
    positions: list[WorkdayParamPositionPublic]


class WorkdayParamsPublic(SQLModel):
    data: list[WorkdayParamPublic]
    count: int


GLOBAL_PARAM_KEY_PATTERN = r"^[a-z][a-z0-9_]{0,63}$"
MAX_GLOBAL_PARAM_NUMBER = Decimal("999999999999.999999")
MIN_GLOBAL_PARAM_NUMBER = Decimal("-999999999999.999999")
VALUE_TYPE_MISMATCH_MESSAGE = "参数值与值类型不匹配"


class GlobalParamCreate(WriteModel):
    """A system-wide statutory parameter; the key is immutable."""

    key: str = Field(min_length=1, max_length=64, pattern=GLOBAL_PARAM_KEY_PATTERN)
    label: str = Field(min_length=1, max_length=100)
    category: str = Field(min_length=1, max_length=32)
    value_type: PayrollGlobalParamType
    numeric_value: DecimalString | None = Field(
        default=None,
        ge=MIN_GLOBAL_PARAM_NUMBER,
        le=MAX_GLOBAL_PARAM_NUMBER,
        max_digits=18,
        decimal_places=6,
    )
    json_value: Any | None = None
    display_order: int | None = None
    is_active: bool = True
    note: str | None = Field(default=None, max_length=500)

    @field_validator("key", mode="before")
    @classmethod
    def _strip_key(cls, value: Any) -> Any:
        return value.strip() if isinstance(value, str) else value

    @field_validator("note", mode="before")
    @classmethod
    def _normalize_global_note(cls, value: Any) -> Any:
        return normalize_note(value)

    @model_validator(mode="after")
    def _check_value_shape(self) -> GlobalParamCreate:
        if self.value_type is PayrollGlobalParamType.NUMBER:
            if self.numeric_value is None:
                raise ValueError("数值参数必须提供数值")
            if self.json_value is not None:
                raise ValueError("数值参数不能提供 JSON 值")
        else:
            if self.json_value is None:
                raise ValueError("JSON 参数必须提供 JSON 值")
            if self.numeric_value is not None:
                raise ValueError("JSON 参数不能提供数值")
        return self


class GlobalParamUpdate(RevisionedUpdate):
    """In-place edit; the key and value type are immutable."""

    label: str | None = Field(default=None, min_length=1, max_length=100)
    category: str | None = Field(default=None, min_length=1, max_length=32)
    numeric_value: DecimalString | None = Field(
        default=None,
        ge=MIN_GLOBAL_PARAM_NUMBER,
        le=MAX_GLOBAL_PARAM_NUMBER,
        max_digits=18,
        decimal_places=6,
    )
    json_value: Any | None = None
    display_order: int | None = None
    is_active: bool | None = None
    note: str | None = Field(default=None, max_length=500)

    @field_validator("note", "change_note", mode="before")
    @classmethod
    def _normalize_update_notes(cls, value: Any) -> Any:
        return normalize_note(value)

    @field_validator("label", "category", "display_order", "is_active")
    @classmethod
    def _not_null(cls, value: Any) -> Any:
        # Defaults are not validated, so this only fires for an explicit null.
        if value is None:
            raise ValueError("该字段不能为空")
        return value


class GlobalParamPublic(ReadModel):
    id: uuid.UUID
    key: str
    label: str
    category: str
    value_type: PayrollGlobalParamType
    numeric_value: CompactDecimalString | None = None
    json_value: Any | None = None
    display_order: int
    is_active: bool
    note: str | None = None
    created_at: datetime
    updated_at: datetime
    revision_no: int


class GlobalParamsPublic(SQLModel):
    data: list[GlobalParamPublic]
    count: int


class CompositionVersionsPublic(SQLModel):
    data: list[CompositionVersionPublic]
    count: int


class ConfigRevisionPublic(ReadModel):
    id: uuid.UUID
    entity_type: PayrollConfigEntityType
    entity_id: uuid.UUID
    version_no: int
    snapshot: dict[str, Any]
    change_note: str | None = None
    changed_by: uuid.UUID | None = None
    changed_by_name: str | None = None
    changed_at: datetime


class ConfigRevisionsPublic(SQLModel):
    data: list[ConfigRevisionPublic]
    count: int
