"""Payroll list performance gate (spec 18.9).

The ADR-0012 pivot must return one page, whole-set totals, and headcount for
1,000 employees within two seconds. The fixture writes result rows directly;
calculation performance has its own kernel gate. This measures the list query,
value pivot, sort, totals, and pagination path.
"""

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
    SalaryFieldCalcMode,
    SalaryFieldCategory,
)
from app.models import (
    Employee,
    PayrollCalcRun,
    PayrollResult,
    PayrollResultValue,
    SalaryFieldDef,
    get_datetime_utc,
)
from app.services.payroll import results as result_service
from tests.utils.factories import (
    create_company,
    create_department,
    create_position,
)
from tests.utils.payroll_factories import create_calc_scheme, create_payroll_month

EMPLOYEES = 1_000
EXTRA_FIELDS = 8
MONTH = date(2026, 9, 1)
BUDGET_SECONDS = 2.0


@pytest.mark.performance
def test_one_thousand_employee_list_within_budget(db: Session) -> None:
    company = create_company(db)
    department = create_department(db, company=company)
    position = create_position(db, company=company, dept=department)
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
    for index in range(EXTRA_FIELDS):
        db.add(
            SalaryFieldDef(
                field_key=f"perf_{index}",
                label=f"性能字段{index}",
                category=SalaryFieldCategory.REFERENCE,
                calc_mode=SalaryFieldCalcMode.FIXED,
                fixed_value=Decimal("100.00"),
                display_order=1_000 + index * 10,
            )
        )
    db.commit()
    fields = list(
        db.exec(
            select(SalaryFieldDef)
            .where(col(SalaryFieldDef.is_active).is_(True))
            .order_by(col(SalaryFieldDef.display_order).asc())
        ).all()
    )

    employees = [
        Employee(
            employee_no=f"E{index:05d}",
            name=f"员工{index}",
            dept_id=department.id,
            position_id=position.id,
            hire_date=date(2025, 1, 1),
            contract_type=ContractType.FULL_TIME,
        )
        for index in range(EMPLOYEES)
    ]
    db.add_all(employees)
    db.flush()
    dept_path = [
        {
            "id": str(department.id),
            "code": department.dept_code,
            "name": department.dept_name,
        }
    ]
    rows = [
        PayrollResult(
            payroll_month_id=month.id,
            calc_run_id=run.id,
            company_id=company.id,
            employee_id=employee.id,
            position_id=position.id,
            dept_id=department.id,
            calc_scheme_id=scheme.id,
            position_code=position.position_code,
            position_name=position.position_name,
            dept_code=department.dept_code,
            dept_name=department.dept_name,
            dept_path=dept_path,
            cost_org_path=[],
            attendance_source={},
        )
        for employee in employees
    ]
    db.add_all(rows)
    db.flush()
    db.add_all(
        PayrollResultValue(
            result_id=result.id,
            field_def_id=field.id,
            value=Decimal("100.00"),
            source=PayrollResultSource.FORMULA,
            produced_by_run_id=run.id,
        )
        for result in rows
        for field in fields
    )
    db.commit()

    started = time.perf_counter()
    page = result_service.list_results(
        db,
        company_id=company.id,
        month=MONTH,
        filters=result_service.ResultFilters(),
        skip=0,
        limit=50,
    )
    elapsed = time.perf_counter() - started

    assert page.count == EMPLOYEES
    assert page.totals.employee_count == EMPLOYEES
    assert len(page.data) == 50
    assert len(page.fields) == 32 + EXTRA_FIELDS
    assert Decimal(page.totals.values["gross"]) == Decimal("100000.00")
    assert elapsed < BUDGET_SECONDS, f"1000-employee list took {elapsed:.3f}s"
