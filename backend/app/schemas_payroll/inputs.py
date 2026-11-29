"""Manual monthly-input schemas (spec 7.9 and 12.3.9).

Manual entry writes the same current-state values as imports, validates with
the same numeric rules, and increments ``payroll_month.input_version`` on every
successful write.
"""

import uuid
from datetime import datetime

from pydantic import Field, field_validator
from sqlmodel import SQLModel

from app.enums import PayrollInputSource, SalaryFieldCategory
from app.schemas_payroll.common import MonthString, WriteModel
from app.services.payroll.formula.catalog import FieldFormat


class InputFieldMetaPublic(SQLModel):
    field_key: str
    label: str
    category: SalaryFieldCategory
    display_order: int
    format: FieldFormat


class PayrollInputEmployeePublic(SQLModel):
    employee_id: uuid.UUID
    employee_no: str
    employee_name: str
    dept_id: uuid.UUID
    dept_name: str
    position_id: uuid.UUID
    position_name: str


class PayrollInputRowPublic(PayrollInputEmployeePublic):
    values: dict[str, str]


class PayrollInputsPublic(SQLModel):
    month: MonthString
    input_version: int
    fields: list[InputFieldMetaPublic]
    data: list[PayrollInputRowPublic]
    count: int


class PayrollInputFieldPublic(InputFieldMetaPublic):
    value: str
    source: PayrollInputSource | None = None
    source_batch_id: uuid.UUID | None = None
    updated_by_name: str | None = None
    updated_at: datetime | None = None


class PayrollInputWarningPublic(SQLModel):
    field_key: str
    code: str
    message: str


class PayrollInputPublic(SQLModel):
    employee: PayrollInputEmployeePublic
    month: MonthString
    input_version: int
    fields: list[PayrollInputFieldPublic]
    warnings: list[PayrollInputWarningPublic]


class PayrollInputValueUpdate(WriteModel):
    field_key: str = Field(min_length=1, max_length=64)
    value: str | None = None


class PayrollInputUpdate(WriteModel):
    values: list[PayrollInputValueUpdate] = Field(min_length=1, max_length=200)

    @field_validator("values")
    @classmethod
    def _unique_fields(
        cls, values: list[PayrollInputValueUpdate]
    ) -> list[PayrollInputValueUpdate]:
        keys = [item.field_key for item in values]
        if len(keys) != len(set(keys)):
            raise ValueError("同一字段不能重复提交")
        return values
