"""Formula catalog, validation, and trial request/response schemas."""

import uuid
from datetime import datetime
from typing import Literal

from pydantic import Field, model_validator

from app.enums import SalaryFieldCalcMode, SalaryFieldCategory
from app.schemas_payroll.common import (
    DecimalString,
    FormulaErrorPublic,
    MonthString,
    ReadModel,
    WriteModel,
)


class FormulaFunctionPublic(ReadModel):
    name: str
    min_args: int
    max_args: int | None
    description: str


class FormulaParameterPublic(ReadModel):
    key: str
    label: str
    kind: Literal["workday", "global"]


class FormulaFieldPublic(ReadModel):
    field_key: str
    label: str
    category: SalaryFieldCategory
    calc_mode: SalaryFieldCalcMode
    source_key: str | None
    default_formula: str | None
    fixed_value: DecimalString | None
    display_order: int
    visible: bool
    is_system: bool
    is_active: bool
    format: Literal["money", "days", "hours", "number"]


class FormulaCatalogPublic(ReadModel):
    engine_version: str
    functions: list[FormulaFunctionPublic]
    numeric_parameters: list[FormulaParameterPublic]
    fields: list[FormulaFieldPublic]


class FormulaValidateRequest(WriteModel):
    field_key: str = Field(min_length=1, max_length=64)
    formula: str = Field(min_length=1)
    calc_scheme_id: uuid.UUID | None = None


class FormulaWarningPublic(ReadModel):
    code: str
    message: str
    field_key: str | None = None
    field_keys: list[str] = Field(default_factory=list)


class FormulaValidationPublic(ReadModel):
    valid: bool
    field_key: str
    normalized_formula: str | None = None
    dependencies: list[str] = Field(default_factory=list)
    topological_order: list[str] = Field(default_factory=list)
    formula_errors: list[FormulaErrorPublic] = Field(default_factory=list)
    warnings: list[FormulaWarningPublic] = Field(default_factory=list)


class FormulaTrialRequest(WriteModel):
    company_id: uuid.UUID
    month: MonthString
    employee_id: uuid.UUID | None = Field(
        default=None, description="留空时使用合成样例"
    )
    calc_scheme_id: uuid.UUID | None = Field(
        default=None, description="试算时使用的计算方案；留空使用岗位装配方案"
    )
    field_key: str | None = Field(
        default=None, min_length=1, max_length=64, description="试算字段"
    )
    formula: str | None = Field(
        default=None, min_length=1, description="草稿公式；留空使用生效公式"
    )
    sample: bool = Field(default=False, description="强制使用合成样例并忽略员工")

    @model_validator(mode="after")
    def _formula_requires_field(self) -> FormulaTrialRequest:
        if self.formula is not None and self.field_key is None:
            raise ValueError("试算公式时必须指定字段")
        return self


class FormulaTrialFieldPublic(ReadModel):
    field_key: str
    label: str
    category: SalaryFieldCategory
    calc_mode: SalaryFieldCalcMode
    source: str
    source_key: str | None
    formula: str | None
    value: DecimalString | None
    format: Literal["money", "days", "hours", "number"]


class FormulaTrialViolationPublic(ReadModel):
    check: str
    expected: str
    actual: str


class AttendanceSourcePublic(ReadModel):
    schema_version: int = 1
    attendance_month_id: uuid.UUID
    attendance_snapshot_id: uuid.UUID
    attendance_snapshot_version: int
    attendance_calc_run_id: uuid.UUID
    calc_version: str
    rules_version: str
    locked_at: datetime
    values: dict[str, str]


class FormulaTrialPublic(ReadModel):
    mode: Literal["employee", "synthetic"]
    sample_label: str | None = None
    engine_version: str
    fields: list[FormulaTrialFieldPublic] = Field(default_factory=list)
    formula_errors: list[FormulaErrorPublic] = Field(default_factory=list)
    violations: list[FormulaTrialViolationPublic] = Field(default_factory=list)
    warnings: list[FormulaWarningPublic] = Field(default_factory=list)
    attendance_source: AttendanceSourcePublic | None = None
