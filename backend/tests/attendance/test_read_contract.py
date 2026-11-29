"""Read-only attendance contract consumed by payroll (payroll spec 7.7, 14.4).

Seam: ``app.services.attendance.read_contract``. Payroll reads a locked
attendance month's month summary in-process and receives frozen value and
source-metadata dataclasses; unlocked or missing sources fail with explicit
contract codes.
"""

import uuid
from dataclasses import FrozenInstanceError, is_dataclass
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import NamedTuple

import pytest
from sqlmodel import Session

from app.core.errors import DomainError
from app.enums import AttendanceMonthStatus
from app.models import (
    AttendanceMonth,
    AttendanceMonthSnapshot,
    AttendanceMonthSummary,
    CalcRun,
    Company,
    Employee,
)
from app.services.attendance import read_contract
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
from tests.utils.source_imports import imported_modules
from tests.utils.user import create_random_user

MONTH = date(2026, 9, 1)
LOCKED_AT = datetime(2026, 10, 5, 2, 0, tzinfo=UTC)


class LockedMonth(NamedTuple):
    company: Company
    employee: Employee
    month: AttendanceMonth
    snapshot: AttendanceMonthSnapshot
    calc_run: CalcRun
    summary: AttendanceMonthSummary


def _locked_month(db: Session) -> LockedMonth:
    company = create_company(db)
    department = create_department(db, company=company)
    position = create_position(db, company=company)
    employee = create_employee(db, dept=department, position=position)
    operator = create_random_user(db)
    month = create_attendance_month(
        db,
        company_id=company.id,
        month=MONTH,
        status=AttendanceMonthStatus.LOCKED,
        is_stale=False,
        locked_at=LOCKED_AT,
    )
    calc_run = create_calc_run(
        db,
        attendance_month_id=month.id,
        calc_version="attendance-calc-v1",
        rules_version="rules-2026.09",
    )
    snapshot = create_month_snapshot(
        db,
        attendance_month_id=month.id,
        calc_run_id=calc_run.id,
        locked_by=operator.id,
        company_id=company.id,
        month=MONTH,
        version=3,
        locked_at=LOCKED_AT,
    )
    summary = create_attendance_month_summary(
        db,
        company_id=company.id,
        attendance_month_id=month.id,
        calc_run_id=calc_run.id,
        employee_id=employee.id,
        weekday_full=Decimal("21.0"),
        weekend_full=Decimal("9.0"),
        weekday_attended=Decimal("20.5"),
        weekend_attended=Decimal("4.0"),
        paid_leave_days=Decimal("0.5"),
        ot_weekday_hours=Decimal("12.50"),
        ot_weekend_hours=Decimal("3.00"),
        ot_holiday_hours=Decimal("0"),
        attendance_deduct=Decimal("-125.50"),
    )
    return LockedMonth(
        company=company,
        employee=employee,
        month=month,
        snapshot=snapshot,
        calc_run=calc_run,
        summary=summary,
    )


def test_reads_the_nine_values_and_source_metadata_for_a_locked_month(
    db: Session,
) -> None:
    locked = _locked_month(db)

    source = read_contract.read_locked_month_summary(
        db,
        company_id=locked.company.id,
        month=MONTH,
        employee_id=locked.employee.id,
    )

    assert source.attendance_month_id == locked.month.id
    assert source.attendance_snapshot_id == locked.snapshot.id
    assert source.attendance_snapshot_version == 3
    assert source.attendance_calc_run_id == locked.calc_run.id
    assert source.calc_version == "attendance-calc-v1"
    assert source.rules_version == "rules-2026.09"
    assert source.locked_at == LOCKED_AT
    assert source.values.weekday_full == Decimal("21.0")
    assert source.values.weekend_full == Decimal("9.0")
    assert source.values.weekday_attended == Decimal("20.5")
    assert source.values.weekend_attended == Decimal("4.0")
    assert source.values.paid_leave_days == Decimal("0.5")
    assert source.values.ot_weekday_hours == Decimal("12.50")
    assert source.values.ot_weekend_hours == Decimal("3.00")
    assert source.values.ot_holiday_hours == Decimal("0.00")
    assert source.values.attendance_deduct == Decimal("-125.50")
    assert is_dataclass(source) and is_dataclass(source.values)
    with pytest.raises(FrozenInstanceError):
        source.values.weekday_full = Decimal("1.0")


def test_missing_attendance_month_fails_with_the_contract_code(db: Session) -> None:
    company = create_company(db)

    with pytest.raises(DomainError) as exc_info:
        read_contract.read_locked_month_summary(
            db,
            company_id=company.id,
            month=MONTH,
            employee_id=uuid.uuid7(),
        )

    assert exc_info.value.code == read_contract.AttendanceReadErrorCode.MONTH_MISSING


def test_unlocked_attendance_month_fails_with_the_contract_code(db: Session) -> None:
    company = create_company(db)
    department = create_department(db, company=company)
    position = create_position(db, company=company)
    employee = create_employee(db, dept=department, position=position)
    create_attendance_month(
        db,
        company_id=company.id,
        month=MONTH,
        status=AttendanceMonthStatus.CALCULATED,
        is_stale=False,
    )

    with pytest.raises(DomainError) as exc_info:
        read_contract.read_locked_month_summary(
            db,
            company_id=company.id,
            month=MONTH,
            employee_id=employee.id,
        )

    assert exc_info.value.code == read_contract.AttendanceReadErrorCode.MONTH_NOT_LOCKED


def test_missing_month_summary_fails_with_the_contract_code(db: Session) -> None:
    locked = _locked_month(db)
    db.delete(locked.summary)
    db.commit()

    with pytest.raises(DomainError) as exc_info:
        read_contract.read_locked_month_summary(
            db,
            company_id=locked.company.id,
            month=MONTH,
            employee_id=locked.employee.id,
        )

    assert exc_info.value.code == read_contract.AttendanceReadErrorCode.SUMMARY_MISSING


def test_summary_run_mismatch_fails_with_the_contract_code(db: Session) -> None:
    locked = _locked_month(db)
    other_run = create_calc_run(db, attendance_month_id=locked.month.id)
    locked.summary.calc_run_id = other_run.id
    db.add(locked.summary)
    db.commit()

    with pytest.raises(DomainError) as exc_info:
        read_contract.read_locked_month_summary(
            db,
            company_id=locked.company.id,
            month=MONTH,
            employee_id=locked.employee.id,
        )

    assert (
        exc_info.value.code == read_contract.AttendanceReadErrorCode.SOURCE_INCONSISTENT
    )


def test_another_company_locked_month_is_not_readable(db: Session) -> None:
    locked = _locked_month(db)
    other_company = create_company(db)

    with pytest.raises(DomainError) as exc_info:
        read_contract.read_locked_month_summary(
            db,
            company_id=other_company.id,
            month=MONTH,
            employee_id=locked.employee.id,
        )

    assert exc_info.value.code == read_contract.AttendanceReadErrorCode.MONTH_MISSING


def test_read_contract_imports_no_payroll_code() -> None:
    imported = imported_modules(read_contract)

    assert not any(
        name.startswith(("app.services.payroll", "app.schemas_payroll"))
        for name in imported
    ), imported


def test_overview_returns_locked_summaries_versions_and_inconsistencies(
    db: Session,
) -> None:
    locked = _locked_month(db)

    overview = read_contract.read_attendance_month_overview(
        db, company_id=locked.company.id, month=MONTH
    )

    assert overview.attendance_month_id == locked.month.id
    assert overview.status is AttendanceMonthStatus.LOCKED
    assert overview.snapshot_id == locked.snapshot.id
    assert overview.snapshot_version == 3
    assert overview.locked_at == LOCKED_AT
    assert overview.calc_run_id == locked.calc_run.id
    assert overview.summaries[locked.employee.id].weekday_full == Decimal("21.0")
    assert overview.inconsistent_employee_ids == frozenset()

    other_run = create_calc_run(db, attendance_month_id=locked.month.id)
    locked.summary.calc_run_id = other_run.id
    db.add(locked.summary)
    db.commit()

    refreshed = read_contract.read_attendance_month_overview(
        db, company_id=locked.company.id, month=MONTH
    )
    assert refreshed.inconsistent_employee_ids == frozenset({locked.employee.id})


def test_overview_describes_missing_and_unlocked_months_without_raising(
    db: Session,
) -> None:
    company = create_company(db)

    missing = read_contract.read_attendance_month_overview(
        db, company_id=company.id, month=MONTH
    )
    assert missing.attendance_month_id is None
    assert missing.status is None
    assert dict(missing.summaries) == {}

    create_attendance_month(
        db,
        company_id=company.id,
        month=MONTH,
        status=AttendanceMonthStatus.CALCULATED,
        is_stale=False,
    )
    unlocked = read_contract.read_attendance_month_overview(
        db, company_id=company.id, month=MONTH
    )
    assert unlocked.status is AttendanceMonthStatus.CALCULATED
    assert unlocked.snapshot_id is None
    assert dict(unlocked.summaries) == {}
