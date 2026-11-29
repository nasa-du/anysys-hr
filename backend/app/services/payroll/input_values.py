"""Current monthly input values shared by import impact and manual entry.

One join loads the month's values keyed by employee and field key. Import
impact, the manual-input list, and single-employee reads all use the same
shape so a value's source and timestamp mean the same thing everywhere.
"""

import uuid

from sqlmodel import Session, col, select

from app.models import PayrollInputValue, PayrollMonthInput, SalaryFieldDef


def values_by_employee(
    session: Session, month_id: uuid.UUID
) -> dict[uuid.UUID, dict[str, PayrollInputValue]]:
    """Return one payroll month's current values keyed by employee and field."""
    values: dict[uuid.UUID, dict[str, PayrollInputValue]] = {}
    rows = session.exec(
        select(PayrollMonthInput, PayrollInputValue, SalaryFieldDef)
        .join(
            PayrollInputValue,
            col(PayrollInputValue.input_id) == col(PayrollMonthInput.id),
        )
        .join(
            SalaryFieldDef,
            col(PayrollInputValue.field_def_id) == col(SalaryFieldDef.id),
        )
        .where(col(PayrollMonthInput.payroll_month_id) == month_id)
    ).all()
    for input_row, value_row, field in rows:
        values.setdefault(input_row.employee_id, {})[field.field_key] = value_row
    return values


def values_for_employee(
    session: Session, month_id: uuid.UUID, employee_id: uuid.UUID
) -> dict[str, PayrollInputValue]:
    """Return one employee's current values keyed by field."""
    rows = session.exec(
        select(PayrollInputValue, SalaryFieldDef)
        .join(
            PayrollMonthInput,
            col(PayrollInputValue.input_id) == col(PayrollMonthInput.id),
        )
        .join(
            SalaryFieldDef,
            col(PayrollInputValue.field_def_id) == col(SalaryFieldDef.id),
        )
        .where(
            col(PayrollMonthInput.payroll_month_id) == month_id,
            col(PayrollMonthInput.employee_id) == employee_id,
        )
    ).all()
    return {field.field_key: value for value, field in rows}
