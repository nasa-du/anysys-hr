"""Shared database setup for payroll calculation adapter tests.

The helpers create configuration and attendance data directly, mirroring the
approved golden-case base data. Business rules stay in the services under
test; these builders only place rows the calculation adapter must read.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

from sqlmodel import Session, col, select

from app.enums import (
    AttendanceMonthStatus,
    EmployeeStatus,
    PayrollInputSource,
    PayrollMonthStatus,
    SalaryFieldCalcMode,
)
from app.models import (
    AttendanceMonth,
    CalcRun,
    CalcScheme,
    CalcSchemeFormula,
    Company,
    CompensationComposition,
    CompensationCompositionVersion,
    Department,
    Employee,
    PayrollInputValue,
    PayrollMonth,
    PayrollMonthInput,
    Position,
    PositionPayrollConfig,
    SalaryFieldDef,
    WorkdayParam,
    get_datetime_utc,
)
from app.services.payroll import month_state
from app.services.payroll.calc.contracts import EmployeeContract
from tests.utils.attendance_factories import (
    create_attendance_month,
    create_attendance_month_summary,
    create_calc_run,
    create_month_snapshot,
)
from tests.utils.factories import (
    create_company,
    create_department,
    create_employee,
    create_position,
)
from tests.utils.payroll_factories import (
    create_calc_scheme,
    create_composition_identity,
    create_position_assembly,
    create_workday_param,
)
from tests.utils.user import create_random_user

DEFAULT_MONTH = date(2026, 9, 1)
DEFAULT_LOCKED_AT = datetime(2026, 10, 5, 2, 0, tzinfo=UTC)

COMPOSITION_AMOUNTS: dict[str, str] = {
    "base_salary": "10000.00",
    "hightemp_subsidy": "300.00",
    "performance_salary": "2000.00",
    "overtime_pay": "1000.00",
    "confidentiality_allowance": "500.00",
    "social_subsidy": "200.00",
    "noncompete_subsidy": "0.00",
}

ATTENDANCE_VALUES: dict[str, str] = {
    "weekday_full": "21.0",
    "weekend_full": "9.0",
    "weekday_attended": "20.0",
    "weekend_attended": "8.0",
    "paid_leave_days": "1.0",
    "ot_weekday_hours": "10.00",
    "ot_weekend_hours": "6.00",
    "ot_holiday_hours": "0.00",
    "attendance_deduct": "-50.00",
}

MONTHLY_INPUT_VALUES: dict[str, str] = {
    "phone_allowance": "100.00",
    "car_allowance": "200.00",
    "other_addon": "0.00",
    "production_bonus": "500.00",
    "commission": "1000.00",
    "admin_deduct": "-100.00",
    "social_this": "-800.00",
    "tax": "-300.00",
    "paid_advance": "-1000.00",
}


@dataclass(frozen=True)
class ConfigBundle:
    company: Company
    department: Department
    position: Position
    composition: CompensationComposition
    version: CompensationCompositionVersion
    workday: WorkdayParam
    scheme: CalcScheme
    assembly: PositionPayrollConfig


@dataclass(frozen=True)
class AttendanceBundle:
    month: AttendanceMonth
    snapshot: Any
    calc_run: CalcRun
    summaries: dict[uuid.UUID, Any]


def create_config_bundle(
    db: Session,
    *,
    company: Company | None = None,
    amounts: dict[str, str] | None = None,
    overrides: dict[str, str] | None = None,
) -> ConfigBundle:
    company = company or create_company(db)
    department = create_department(db, company=company)
    position = create_position(db, company=company)
    composition = create_composition_identity(db, company=company)
    amount_values = {
        key: Decimal(value) for key, value in (amounts or COMPOSITION_AMOUNTS).items()
    }
    version = CompensationCompositionVersion(
        comp_id=composition.id,
        version_no=1,
        **amount_values,
        total_package=sum(amount_values.values(), Decimal("0.00")),
    )
    db.add(version)
    db.commit()
    db.refresh(version)
    workday = create_workday_param(db, company=company)
    scheme = create_calc_scheme(db, company=company)
    _add_overrides(db, scheme, overrides or {})
    assembly = create_position_assembly(
        db,
        position=position,
        comp_id=composition.id,
        calc_scheme_id=scheme.id,
        workday_param_id=workday.id,
    )
    return ConfigBundle(
        company=company,
        department=department,
        position=position,
        composition=composition,
        version=version,
        workday=workday,
        scheme=scheme,
        assembly=assembly,
    )


def _add_overrides(db: Session, scheme: CalcScheme, overrides: dict[str, str]) -> None:
    if not overrides:
        return
    field_ids = {
        row.field_key: row.id
        for row in db.exec(
            select(SalaryFieldDef).where(
                col(SalaryFieldDef.field_key).in_(list(overrides))
            )
        ).all()
    }
    for field_key, formula in overrides.items():
        db.add(
            CalcSchemeFormula(
                calc_scheme_id=scheme.id,
                field_def_id=field_ids[field_key],
                formula_expr=formula,
            )
        )
    db.commit()


def create_scope_employee(
    db: Session,
    bundle: ConfigBundle,
    *,
    employee_no: str | None = None,
    employee_name: str | None = None,
    dept: Department | None = None,
    position: Position | None = None,
    cost_org: Any | None = None,
    hire_date: date | None = None,
    resign_date: date | None = None,
    status: EmployeeStatus = EmployeeStatus.ACTIVE,
) -> Employee:
    return create_employee(
        db,
        dept=dept or bundle.department,
        position=position or bundle.position,
        employee_no=employee_no,
        name=employee_name,
        cost_org=cost_org,
        hire_date=hire_date,
        resign_date=resign_date,
        status=status,
    )


def _employee_id(employee: EmployeeContract | Employee) -> uuid.UUID:
    if isinstance(employee, EmployeeContract):
        return employee.employee_id
    return employee.id


def lock_attendance(
    db: Session,
    *,
    company: Company,
    month: date,
    employees: list[Any],
    values: dict[str, str] | None = None,
) -> AttendanceBundle:
    operator = create_random_user(db)
    attendance_month = create_attendance_month(
        db,
        company_id=company.id,
        month=month,
        status=AttendanceMonthStatus.LOCKED,
        is_stale=False,
        locked_at=DEFAULT_LOCKED_AT,
    )
    calc_run = create_calc_run(
        db,
        attendance_month_id=attendance_month.id,
        calc_version="attendance-calc-v1",
        rules_version="rules-2026.09",
    )
    snapshot = create_month_snapshot(
        db,
        attendance_month_id=attendance_month.id,
        calc_run_id=calc_run.id,
        locked_by=operator.id,
        company_id=company.id,
        month=month,
        version=3,
        locked_at=DEFAULT_LOCKED_AT,
    )
    summary_values = {
        key: Decimal(value) for key, value in (values or ATTENDANCE_VALUES).items()
    }
    summaries = {
        _employee_id(employee): create_attendance_month_summary(
            db,
            company_id=company.id,
            attendance_month_id=attendance_month.id,
            calc_run_id=calc_run.id,
            employee_id=_employee_id(employee),
            **summary_values,
        )
        for employee in employees
    }
    return AttendanceBundle(
        month=attendance_month,
        snapshot=snapshot,
        calc_run=calc_run,
        summaries=summaries,
    )


def ensure_payroll_month(
    db: Session, *, company_id: uuid.UUID, month: date
) -> PayrollMonth:
    month_row = month_state.get_or_create_month(db, company_id, month)
    db.commit()
    db.refresh(month_row)
    return month_row


def add_monthly_inputs(
    db: Session,
    *,
    company_id: uuid.UUID,
    month: date,
    employees: list[Employee],
    values: dict[str, str] | None = None,
    source: PayrollInputSource = PayrollInputSource.IMPORT,
    source_batch_id: uuid.UUID | None = None,
) -> PayrollMonth:
    month_row = ensure_payroll_month(db, company_id=company_id, month=month)
    field_rows = {
        row.field_key: row
        for row in db.exec(
            select(SalaryFieldDef).where(
                col(SalaryFieldDef.field_key).in_(list(values or MONTHLY_INPUT_VALUES))
            )
        ).all()
    }
    now = get_datetime_utc()
    for employee in employees:
        input_row = db.exec(
            select(PayrollMonthInput).where(
                col(PayrollMonthInput.payroll_month_id) == month_row.id,
                col(PayrollMonthInput.employee_id) == employee.id,
            )
        ).first()
        if input_row is None:
            input_row = PayrollMonthInput(
                payroll_month_id=month_row.id,
                employee_id=employee.id,
                created_at=now,
                updated_at=now,
            )
            db.add(input_row)
            db.flush()
        for field_key, raw_value in (values or MONTHLY_INPUT_VALUES).items():
            db.add(
                PayrollInputValue(
                    input_id=input_row.id,
                    field_def_id=field_rows[field_key].id,
                    value=Decimal(raw_value),
                    source=source,
                    source_batch_id=source_batch_id,
                    updated_at=now,
                )
            )
    month_row.input_version += 1
    month_row.updated_at = now
    db.add(month_row)
    db.commit()
    db.refresh(month_row)
    return month_row


def create_payroll_month_row(
    db: Session,
    *,
    company: Company,
    month: date,
    status: PayrollMonthStatus = PayrollMonthStatus.DRAFT,
    config_stale: bool = False,
) -> PayrollMonth:
    row = PayrollMonth(
        company_id=company.id,
        month=month.replace(day=1),
        status=status,
        config_stale=config_stale,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def active_import_fields(db: Session) -> list[SalaryFieldDef]:
    return list(
        db.exec(
            select(SalaryFieldDef).where(
                col(SalaryFieldDef.calc_mode) == SalaryFieldCalcMode.IMPORT,
                col(SalaryFieldDef.is_active).is_(True),
            )
        ).all()
    )
