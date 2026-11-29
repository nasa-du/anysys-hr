"""Attendance read-contract adapter (payroll spec 7.6, 7.7, 8.7).

Seam: ``app.services.payroll.calc.attendance_source.load_attendance_contract``.
Every failure carries payroll's own code and employee blockers.
"""

from datetime import date
from decimal import Decimal

import pytest
from sqlmodel import Session

from app.core.errors import DomainError
from app.enums import AttendanceMonthStatus
from app.services.payroll.calc import attendance_source, context
from app.services.payroll.calc.contracts import EmployeeContract
from tests.payroll.calc_fixtures import (
    ATTENDANCE_VALUES,
    ConfigBundle,
    create_config_bundle,
    create_scope_employee,
    lock_attendance,
)
from tests.utils.attendance_factories import (
    create_attendance_month,
    create_calc_run,
)

MONTH = date(2026, 9, 1)


def _scope(db: Session, count: int = 1) -> tuple[ConfigBundle, list[EmployeeContract]]:
    bundle = create_config_bundle(db)
    for index in range(count):
        create_scope_employee(
            db,
            bundle,
            employee_no=f"E{index + 1:04d}",
            employee_name=f"员工{index + 1}",
            hire_date=date(2025, 1, 1),
        )
    contracts = context.resolve_employee_scope(
        db, company_id=bundle.company.id, month=MONTH
    )
    return bundle, list(contracts)


def test_fresh_locked_summary_returns_the_nine_values_and_source_metadata(
    db: Session,
) -> None:
    bundle, employees = _scope(db)
    attendance = lock_attendance(
        db, company=bundle.company, month=MONTH, employees=employees
    )

    contract = attendance_source.load_attendance_contract(
        db, company_id=bundle.company.id, month=MONTH, employees=employees
    )

    assert contract.attendance_month_id == attendance.month.id
    assert contract.attendance_snapshot_id == attendance.snapshot.id
    assert contract.attendance_snapshot_version == 3
    assert contract.attendance_calc_run_id == attendance.calc_run.id
    assert contract.calc_version == "attendance-calc-v1"
    assert contract.rules_version == "rules-2026.09"
    values = contract.employee_values(employees[0].employee_id)
    assert values.weekday_full == Decimal("21.0")
    assert values.weekday_attended == Decimal("20.0")
    assert values.ot_weekday_hours == Decimal("10.00")
    assert values.attendance_deduct == Decimal("-50.00")
    assert values.inputs() == {
        key: Decimal(value) for key, value in ATTENDANCE_VALUES.items()
    }


def test_missing_month_is_a_payroll_blocker(db: Session) -> None:
    bundle, employees = _scope(db)

    with pytest.raises(DomainError) as exc_info:
        attendance_source.load_attendance_contract(
            db, company_id=bundle.company.id, month=MONTH, employees=employees
        )

    assert exc_info.value.code == "attendance_month_missing"


def test_unlocked_month_is_a_payroll_blocker(db: Session) -> None:
    bundle, employees = _scope(db)
    create_attendance_month(
        db,
        company_id=bundle.company.id,
        month=MONTH,
        status=AttendanceMonthStatus.CALCULATED,
        is_stale=False,
    )

    with pytest.raises(DomainError) as exc_info:
        attendance_source.load_attendance_contract(
            db, company_id=bundle.company.id, month=MONTH, employees=employees
        )

    assert exc_info.value.code == "attendance_month_not_locked"


def test_locked_month_without_snapshot_is_inconsistent(db: Session) -> None:
    bundle, employees = _scope(db)
    create_attendance_month(
        db,
        company_id=bundle.company.id,
        month=MONTH,
        status=AttendanceMonthStatus.LOCKED,
        is_stale=False,
    )

    with pytest.raises(DomainError) as exc_info:
        attendance_source.load_attendance_contract(
            db, company_id=bundle.company.id, month=MONTH, employees=employees
        )

    assert exc_info.value.code == "attendance_source_inconsistent"


def test_missing_summary_lists_every_affected_employee(db: Session) -> None:
    bundle, employees = _scope(db, count=3)
    present = [employees[0]]
    attendance = lock_attendance(
        db, company=bundle.company, month=MONTH, employees=present
    )

    with pytest.raises(DomainError) as exc_info:
        attendance_source.load_attendance_contract(
            db, company_id=bundle.company.id, month=MONTH, employees=employees
        )

    error = exc_info.value
    assert error.code == "attendance_summary_missing"
    assert error.blocker_count == 2
    assert [blocker.code for blocker in error.blockers or []] == ["E0002", "E0003"]
    assert {blocker.id for blocker in error.blockers or []} == {
        employees[1].employee_id,
        employees[2].employee_id,
    }
    assert attendance.summaries[employees[0].employee_id] is not None


def test_inconsistent_summary_run_lists_the_employee(db: Session) -> None:
    bundle, employees = _scope(db)
    attendance = lock_attendance(
        db, company=bundle.company, month=MONTH, employees=employees
    )
    other_run = create_calc_run(db, attendance_month_id=attendance.month.id)
    summary = attendance.summaries[employees[0].employee_id]
    summary.calc_run_id = other_run.id
    db.add(summary)
    db.commit()

    with pytest.raises(DomainError) as exc_info:
        attendance_source.load_attendance_contract(
            db, company_id=bundle.company.id, month=MONTH, employees=employees
        )

    error = exc_info.value
    assert error.code == "attendance_source_inconsistent"
    assert error.blocker_count == 1
    assert error.blockers is not None
    assert error.blockers[0].code == "E0001"


def test_employee_blocker_list_is_capped_at_one_hundred(db: Session) -> None:
    bundle, employees = _scope(db, count=101)
    lock_attendance(db, company=bundle.company, month=MONTH, employees=[employees[0]])

    with pytest.raises(DomainError) as exc_info:
        attendance_source.load_attendance_contract(
            db, company_id=bundle.company.id, month=MONTH, employees=employees
        )

    error = exc_info.value
    assert error.code == "attendance_summary_missing"
    assert error.blocker_count == 100
    assert len(error.blockers or []) == 100
