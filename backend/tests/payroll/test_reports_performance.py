"""Department summary performance gate (spec 10.9 and 18.9).

The frozen-path tree, inclusive roll-up, and whole-company totals must stay
under two seconds for 1,000 employees. Result rows are written directly; the
calculation kernel has its own gates.
"""

from __future__ import annotations

import time
from datetime import date
from decimal import Decimal

import pytest
from sqlmodel import Session, col, select

from app.enums import (
    ContractType,
    PayrollCalcRunStatus,
    PayrollCalcRunTrigger,
    PayrollMonthStatus,
    PayrollResultSource,
)
from app.models import (
    Employee,
    PayrollCalcRun,
    PayrollResult,
    PayrollResultValue,
    SalaryFieldDef,
    get_datetime_utc,
)
from app.services.payroll import reports as report_service
from tests.utils.factories import (
    create_company,
    create_department,
    create_position,
)
from tests.utils.payroll_factories import create_calc_scheme, create_payroll_month

EMPLOYEES = 1_000
MONTH = date(2026, 9, 1)
BUDGET_SECONDS = 2.0
AMOUNT_KEYS = ("gross", "social_this", "tax", "paid_advance", "net")


@pytest.mark.performance
def test_one_thousand_employee_department_summary_within_budget(
    db: Session,
) -> None:
    company = create_company(db)
    root = create_department(
        db, company=company, dept_code="DPERF", dept_name="总部"
    )
    child = create_department(
        db, company=company, parent=root, dept_code="DCHILD", dept_name="生产部"
    )
    leaf = create_department(
        db, company=company, parent=child, dept_code="DLEAF", dept_name="一车间"
    )
    position = create_position(db, company=company, dept=leaf)
    scheme = create_calc_scheme(db, company=company)
    month = create_payroll_month(
        db, company=company, month=MONTH, status=PayrollMonthStatus.CALCULATED
    )
    now = get_datetime_utc()
    run = PayrollCalcRun(
        payroll_month_id=month.id,
        trigger=PayrollCalcRunTrigger.INITIAL,
        status=PayrollCalcRunStatus.SUCCEEDED,
        config_snapshot_version=1,
        config_snapshot={},
        input_version=0,
        input_snapshot={},
        started_at=now,
        finished_at=now,
    )
    db.add(run)
    db.commit()

    employees = [
        Employee(
            employee_no=f"E{index:05d}",
            name=f"员工{index}",
            dept_id=leaf.id,
            position_id=position.id,
            hire_date=date(2025, 1, 1),
            contract_type=ContractType.FULL_TIME,
        )
        for index in range(EMPLOYEES)
    ]
    db.add_all(employees)
    db.flush()
    dept_path = [
        {"id": str(node.id), "code": node.dept_code, "name": node.dept_name}
        for node in (root, child, leaf)
    ]
    results = [
        PayrollResult(
            payroll_month_id=month.id,
            calc_run_id=run.id,
            company_id=company.id,
            employee_id=employee.id,
            position_id=position.id,
            dept_id=leaf.id,
            calc_scheme_id=scheme.id,
            position_code=position.position_code,
            position_name=position.position_name,
            dept_code=leaf.dept_code,
            dept_name=leaf.dept_name,
            dept_path=dept_path,
            cost_org_path=[],
            attendance_source={},
        )
        for employee in employees
    ]
    db.add_all(results)
    db.flush()

    amount_fields = list(
        db.exec(
            select(SalaryFieldDef).where(
                col(SalaryFieldDef.field_key).in_(AMOUNT_KEYS)
            )
        ).all()
    )
    assert amount_fields
    db.add_all(
        PayrollResultValue(
            result_id=result.id,
            field_def_id=field.id,
            value=Decimal("100.00"),
            source=PayrollResultSource.FORMULA,
            produced_by_run_id=run.id,
        )
        for result in results
        for field in amount_fields
    )
    db.commit()

    started = time.perf_counter()
    summary, _context = report_service.build_department_summary(
        db, company_id=company.id, month=MONTH
    )
    elapsed = time.perf_counter() - started

    assert summary.data_source == "current"
    assert summary.totals.headcount == EMPLOYEES
    assert [row.headcount for row in summary.data] == [
        EMPLOYEES,
        EMPLOYEES,
        EMPLOYEES,
    ]
    assert summary.totals.gross == "100000.00"
    assert elapsed < BUDGET_SECONDS, f"department summary took {elapsed:.3f}s"
