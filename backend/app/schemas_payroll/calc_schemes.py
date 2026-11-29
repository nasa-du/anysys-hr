"""Calculation scheme, formula override, and effective-formula schemas.

A scheme is a named container of formula overrides only (spec 4.4, 4.5, 5.3,
and 12.3.2). PUT replaces the full override list; results separate the stored
overrides from the effective formula set.
"""

import uuid
from datetime import datetime
from typing import Literal

from pydantic import Field, field_validator, model_validator

from app.schemas_basic import CODE_PATTERN, normalize_note
from app.schemas_payroll.common import (
    FormulaErrorPublic,
    ReadModel,
    WriteModel,
)
from app.schemas_payroll.config import RevisionedUpdate
from app.schemas_payroll.formulas import FormulaWarningPublic
from app.services.common import normalize_code


class CalcSchemeCreate(WriteModel):
    company_id: uuid.UUID
    calc_code: str = Field(min_length=1, max_length=32, pattern=CODE_PATTERN)
    calc_name: str = Field(min_length=1, max_length=100)
    is_active: bool = True
    note: str | None = Field(default=None, max_length=500)

    @field_validator("calc_code", mode="before")
    @classmethod
    def _normalize_calc_code(cls, value: object) -> object:
        return normalize_code(value) if isinstance(value, str) else value

    @field_validator("note", mode="before")
    @classmethod
    def _normalize_scheme_note(cls, value: object) -> object:
        return normalize_note(value)


class CalcSchemeUpdate(RevisionedUpdate):
    """Metadata only; formula overrides change through the aggregate PUT."""

    calc_name: str | None = Field(default=None, min_length=1, max_length=100)
    note: str | None = Field(default=None, max_length=500)
    is_active: bool | None = None

    @field_validator("note", "change_note", mode="before")
    @classmethod
    def _normalize_update_notes(cls, value: object) -> object:
        return normalize_note(value)

    @field_validator("calc_name", "is_active")
    @classmethod
    def _not_null(cls, value: object) -> object:
        if value is None:
            raise ValueError("该字段不能为空")
        return value


class CalcSchemePublic(ReadModel):
    id: uuid.UUID
    company_id: uuid.UUID
    calc_code: str
    calc_name: str
    is_active: bool
    note: str | None = None
    created_at: datetime
    updated_at: datetime
    revision_no: int
    override_count: int
    position_count: int


class CalcSchemesPublic(ReadModel):
    data: list[CalcSchemePublic]
    count: int


class CalcSchemeFormulaInput(WriteModel):
    field_key: str = Field(min_length=1, max_length=64)
    formula: str = Field(min_length=1)
    note: str | None = Field(default=None, max_length=500)

    @field_validator("note", mode="before")
    @classmethod
    def _normalize_formula_note(cls, value: object) -> object:
        return normalize_note(value)


class CalcSchemeFormulasUpdate(WriteModel):
    """Aggregate save: the submitted list is the complete override set."""

    formulas: list[CalcSchemeFormulaInput]
    base_revision_no: int = Field(ge=0)
    change_note: str | None = Field(default=None, max_length=500)

    @field_validator("change_note", mode="before")
    @classmethod
    def _normalize_change_note(cls, value: object) -> object:
        return normalize_note(value)

    @model_validator(mode="after")
    def _unique_field_keys(self) -> CalcSchemeFormulasUpdate:
        seen: set[str] = set()
        for item in self.formulas:
            if item.field_key in seen:
                raise ValueError(f"字段 {item.field_key} 重复覆盖")
            seen.add(item.field_key)
        return self


class CalcSchemeOverridePublic(ReadModel):
    field_key: str
    label: str
    formula: str
    note: str | None = None


class EffectiveFormulaPublic(ReadModel):
    field_key: str
    label: str
    source: Literal["override", "default"]
    formula: str | None = None
    normalized_formula: str | None = None
    dependencies: list[str] = Field(default_factory=list)
    parameters: list[str] = Field(default_factory=list)


class CalcSchemeFormulasPublic(ReadModel):
    scheme_id: uuid.UUID
    revision_no: int
    engine_version: str
    formula_hash: str
    valid: bool
    overrides: list[CalcSchemeOverridePublic]
    effective_formulas: list[EffectiveFormulaPublic]
    topological_order: list[str]
    formula_errors: list[FormulaErrorPublic] = Field(default_factory=list)
    warnings: list[FormulaWarningPublic] = Field(default_factory=list)
