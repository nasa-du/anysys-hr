"""Result persistence for one successful payroll calculation.

Results are one current row per employee per month, overwritten by each
successful run (spec 4.12, 4.13, and 8.5). Values of deactivated fields are
retained with their original ``produced_by_run_id``; active fields upsert and
record the new producer. Employees who left the scope lose their result row in
the same transaction.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlmodel import Session, col, select

from app.enums import PayrollMonthStatus
from app.models import (
    PayrollCalcRun,
    PayrollMonth,
    PayrollResult,
    PayrollResultValue,
    get_datetime_utc,
)
from app.services.payroll.calc.contracts import (
    CalculationOutcome,
    EmployeeResult,
    FieldResult,
    path_payload,
)


def persist_results(
    session: Session,
    *,
    month_row: PayrollMonth,
    calc_run: PayrollCalcRun,
    outcome: CalculationOutcome,
) -> None:
    """Upsert in-scope results and values; remove results outside the scope."""
    now = get_datetime_utc()
    existing_results = {
        row.employee_id: row
        for row in session.exec(
            select(PayrollResult).where(
                col(PayrollResult.payroll_month_id) == month_row.id
            )
        ).all()
    }
    existing_values: dict[uuid.UUID, dict[uuid.UUID, PayrollResultValue]] = {}
    if existing_results:
        rows = session.exec(
            select(PayrollResultValue).where(
                col(PayrollResultValue.result_id).in_(
                    [result.id for result in existing_results.values()]
                )
            )
        ).all()
        for row in rows:
            existing_values.setdefault(row.result_id, {})[row.field_def_id] = row

    for employee_result in outcome.results:
        result = existing_results.pop(employee_result.employee.employee_id, None)
        if result is None:
            result = PayrollResult(
                payroll_month_id=month_row.id,
                calc_run_id=calc_run.id,
                company_id=month_row.company_id,
                employee_id=employee_result.employee.employee_id,
                position_id=employee_result.employee.position_id,
                dept_id=employee_result.employee.dept_id,
                cost_org_id=employee_result.employee.cost_org_id,
                calc_scheme_id=employee_result.employee.calc_scheme_id,
                position_code=employee_result.employee.position_code,
                position_name=employee_result.employee.position_name,
                dept_code=employee_result.employee.dept_code,
                dept_name=employee_result.employee.dept_name,
                cost_org_code=employee_result.employee.cost_org_code,
                cost_org_name=employee_result.employee.cost_org_name,
                dept_path=path_payload(employee_result.employee.dept_path),
                cost_org_path=path_payload(employee_result.employee.cost_org_path),
                attendance_source=dict(employee_result.attendance_source),
                created_at=now,
                updated_at=now,
            )
        else:
            _update_result(result, employee_result, calc_run.id, now)
        session.add(result)
        session.flush()
        value_rows = existing_values.get(result.id, {})
        for field_result in employee_result.fields:
            value_row = value_rows.pop(field_result.field_def_id, None)
            if value_row is None:
                session.add(
                    PayrollResultValue(
                        result_id=result.id,
                        field_def_id=field_result.field_def_id,
                        value=field_result.value,
                        source=field_result.source,
                        produced_by_run_id=calc_run.id,
                        created_at=now,
                        updated_at=now,
                    )
                )
            else:
                _update_value(value_row, field_result, calc_run.id, now)
                session.add(value_row)

    for stale_result in existing_results.values():
        session.delete(stale_result)
    session.flush()


def _update_result(
    result: PayrollResult,
    employee_result: EmployeeResult,
    run_id: uuid.UUID,
    now: datetime,
) -> None:
    employee = employee_result.employee
    result.calc_run_id = run_id
    result.position_id = employee.position_id
    result.dept_id = employee.dept_id
    result.cost_org_id = employee.cost_org_id
    result.calc_scheme_id = employee.calc_scheme_id
    result.position_code = employee.position_code
    result.position_name = employee.position_name
    result.dept_code = employee.dept_code
    result.dept_name = employee.dept_name
    result.cost_org_code = employee.cost_org_code
    result.cost_org_name = employee.cost_org_name
    result.dept_path = path_payload(employee.dept_path)
    result.cost_org_path = path_payload(employee.cost_org_path)
    result.attendance_source = dict(employee_result.attendance_source)
    result.updated_at = now


def _update_value(
    row: PayrollResultValue,
    field_result: FieldResult,
    run_id: uuid.UUID,
    now: datetime,
) -> None:
    row.value = field_result.value
    row.source = field_result.source
    row.produced_by_run_id = run_id
    row.updated_at = now


def update_month_success(
    session: Session,
    *,
    month_row: PayrollMonth,
    finished_at: datetime,
    config_stale: bool | None,
    config_stale_detail: dict[str, object] | None,
) -> None:
    """Set the month calculated and apply the configuration-staleness recheck.

    ``config_stale`` is ``None`` for a historical month, where the stored flag
    is left untouched (spec 5.8 and 8.4).
    """
    month_row.status = PayrollMonthStatus.CALCULATED
    month_row.calculated_at = finished_at
    month_row.updated_at = finished_at
    if config_stale is not None:
        month_row.config_stale = config_stale
        month_row.config_stale_detail = config_stale_detail if config_stale else None
    session.add(month_row)
