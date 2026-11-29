"""Attendance read-contract adapter used by payroll calculation.

Payroll reads a locked attendance month only through
``app.services.attendance.read_contract``. This module aggregates the strict
per-employee sources into the kernel's frozen ``AttendanceContract`` and maps
missing/unlocked/incomplete/inconsistent sources to payroll blockers that
list the affected employees (spec 7.6, 7.7, and 8.7).
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import date

from sqlmodel import Session

from app.core.errors import DomainError
from app.enums import AttendanceMonthStatus
from app.services.attendance import read_contract
from app.services.payroll.calc.contracts import (
    AttendanceContract,
    AttendanceValues,
    EmployeeContract,
)
from app.services.payroll.common import blocked_by_employees
from app.services.payroll.errors import PAYROLL_ERROR_MESSAGES, PayrollErrorCode

SUMMARY_MISSING_MESSAGE = "有 {count} 名员工缺少考勤月汇总"
SOURCE_INCONSISTENT_MESSAGE = "有 {count} 名员工的考勤月汇总与锁定快照不一致"


def _employee_identities(
    employees: Sequence[EmployeeContract],
) -> list[tuple[uuid.UUID, str, str]]:
    return [
        (employee.employee_id, employee.employee_no, employee.employee_name)
        for employee in employees
    ]


def _attendance_values(
    values: read_contract.AttendanceSourceValues,
) -> AttendanceValues:
    return AttendanceValues(
        weekday_full=values.weekday_full,
        weekend_full=values.weekend_full,
        weekday_attended=values.weekday_attended,
        weekend_attended=values.weekend_attended,
        paid_leave_days=values.paid_leave_days,
        ot_weekday_hours=values.ot_weekday_hours,
        ot_weekend_hours=values.ot_weekend_hours,
        ot_holiday_hours=values.ot_holiday_hours,
        attendance_deduct=values.attendance_deduct,
    )


def load_attendance_contract(
    session: Session,
    *,
    company_id: uuid.UUID,
    month: date,
    employees: Sequence[EmployeeContract],
) -> AttendanceContract:
    """Read one locked attendance month for every in-scope employee.

    The overview call reports every missing or inconsistent summary at once,
    so the failure carries employee details instead of only the first row the
    strict per-employee contract happens to reach.
    """
    overview = read_contract.read_attendance_month_overview(
        session, company_id=company_id, month=month
    )
    if overview.attendance_month_id is None:
        raise DomainError(
            PayrollErrorCode.ATTENDANCE_MONTH_MISSING,
            PAYROLL_ERROR_MESSAGES[PayrollErrorCode.ATTENDANCE_MONTH_MISSING],
        )
    if overview.status is not AttendanceMonthStatus.LOCKED:
        raise DomainError(
            PayrollErrorCode.ATTENDANCE_MONTH_NOT_LOCKED,
            PAYROLL_ERROR_MESSAGES[PayrollErrorCode.ATTENDANCE_MONTH_NOT_LOCKED],
        )
    if overview.snapshot_id is None or overview.calc_run_id is None:
        raise DomainError(
            PayrollErrorCode.ATTENDANCE_SOURCE_INCONSISTENT,
            PAYROLL_ERROR_MESSAGES[PayrollErrorCode.ATTENDANCE_SOURCE_INCONSISTENT],
        )

    missing = [
        employee
        for employee in employees
        if employee.employee_id not in overview.summaries
    ]
    if missing:
        raise blocked_by_employees(
            PayrollErrorCode.ATTENDANCE_SUMMARY_MISSING,
            SUMMARY_MISSING_MESSAGE.format(count=len(missing)),
            _employee_identities(missing),
        )

    inconsistent = [
        employee
        for employee in employees
        if employee.employee_id in overview.inconsistent_employee_ids
    ]
    if inconsistent:
        raise blocked_by_employees(
            PayrollErrorCode.ATTENDANCE_SOURCE_INCONSISTENT,
            SOURCE_INCONSISTENT_MESSAGE.format(count=len(inconsistent)),
            _employee_identities(inconsistent),
        )

    sources: dict[uuid.UUID, read_contract.AttendanceSource] = {}
    for employee in employees:
        try:
            sources[employee.employee_id] = read_contract.read_locked_month_summary(
                session,
                company_id=company_id,
                month=month,
                employee_id=employee.employee_id,
            )
        except DomainError as error:
            code = (
                PayrollErrorCode.ATTENDANCE_SUMMARY_MISSING
                if error.code == read_contract.AttendanceReadErrorCode.SUMMARY_MISSING
                else PayrollErrorCode.ATTENDANCE_SOURCE_INCONSISTENT
            )
            raise blocked_by_employees(
                code,
                PAYROLL_ERROR_MESSAGES[code],
                _employee_identities([employee]),
            ) from error

    first = next(iter(sources.values()))
    return AttendanceContract(
        attendance_month_id=first.attendance_month_id,
        attendance_snapshot_id=first.attendance_snapshot_id,
        attendance_snapshot_version=first.attendance_snapshot_version,
        attendance_calc_run_id=first.attendance_calc_run_id,
        calc_version=first.calc_version,
        rules_version=first.rules_version,
        locked_at=first.locked_at,
        employees={
            employee_id: _attendance_values(source.values)
            for employee_id, source in sources.items()
        },
    )
