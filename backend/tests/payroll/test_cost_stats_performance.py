"""Cost statistics performance gate (spec 11.8 and 18.9).

The frozen-path tree, inclusive roll-up, unassigned row, and company KPIs must
stay under two seconds for 1,000 employees. Result rows are written directly;
the calculation kernel has its own gates.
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
from app.services.payroll import cost_stats as cost_stats_service
from tests.utils.factories import (
    create_company,
    create_cost_center,
    create_department,
    create_position,
)
from tests.utils.payroll_factories import create_calc_scheme, create_payroll_month

EMPLOYEES = 1_000
UNASSIGNED = 100
MONTH = date(2026, 9, 1)
BUDGET_SECONDS = 2.0
AMOUNT_KEYS = ("gross", "social_this", "tax", "net")


@pytest.mark.performance
def test_one_thousand_employee_cost_stats_within_budget(db: Session) -> None:
    company = create_company(db)
    root = create_cost_center(
        db,
        company=company,
        cost_org_code="KROOT",
        cost_org_name="生产成本中心",
        budget=Decimal("100000.00"),
    )
    child = create_cost_center(
        db,
        company=company,
        parent=root,
        cost_org_code="KCHILD",
        cost_org_name="一车间",
        budget=Decimal("0.00"),
    )
    leaf = create_cost_center(
        db,
        company=company,
        parent=child,
        cost_org_code="KLEAF",
        cost_org_name="一组",
        budget=Decimal("0.00"),
    )
    dept = create_department(db, company=company, dept_code="DPERF", dept_name="总部")
    position = create_position(db, company=company, dept=dept)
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
            dept_id=dept.id,
            position_id=position.id,
            hire_date=date(2025, 1, 1),
            contract_type=ContractType.FULL_TIME,
        )
        for index in range(EMPLOYEES)
    ]
    db.add_all(employees)
    db.flush()
    path = [
        {"id": str(node.id), "code": node.cost_org_code, "name": node.cost_org_name}
        for node in (root, child, leaf)
    ]
    unassigned_total = UNASSIGNED
    assigned_total = EMPLOYEES - unassigned_total
    results = [
        PayrollResult(
            payroll_month_id=month.id,
            calc_run_id=run.id,
            company_id=company.id,
            employee_id=employee.id,
            position_id=position.id,
            dept_id=dept.id,
            cost_org_id=leaf.id if index < assigned_total else None,
            calc_scheme_id=scheme.id,
            position_code=position.position_code,
            position_name=position.position_name,
            dept_code=dept.dept_code,
            dept_name=dept.dept_name,
            cost_org_code=leaf.cost_org_code if index < assigned_total else None,
            cost_org_name=leaf.cost_org_name if index < assigned_total else None,
            dept_path=[
                {"id": str(dept.id), "code": dept.dept_code, "name": dept.dept_name}
            ],
            cost_org_path=path if index < assigned_total else [],
            attendance_source={},
        )
        for index, employee in enumerate(employees)
    ]
    db.add_all(results)
    db.flush()

    amount_fields = list(
        db.exec(
            select(SalaryFieldDef).where(col(SalaryFieldDef.field_key).in_(AMOUNT_KEYS))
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
    report = cost_stats_service.build_cost_stats(db, company_id=company.id, month=MONTH)
    elapsed = time.perf_counter() - started

    assert report.data_source == "current"
    assert report.company_kpis.headcount == EMPLOYEES
    assert report.company_kpis.gross == "100000.00"
    assert report.unassigned is not None
    assert report.unassigned.headcount == unassigned_total
    assert report.unassigned.gross == "10000.00"
    by_code = {row.cost_org_code: row for row in report.data}
    assert by_code["KROOT"].headcount == assigned_total
    assert by_code["KCHILD"].headcount == assigned_total
    assert by_code["KLEAF"].headcount == assigned_total
    assert by_code["KROOT"].gross == "90000.00"
    assert elapsed < BUDGET_SECONDS, f"cost statistics took {elapsed:.3f}s"

    started = time.perf_counter()
    drill = cost_stats_service.list_cost_stat_employees(
        db,
        company_id=company.id,
        month=MONTH,
        cost_org_id=root.id,
        include_descendants=True,
        unassigned=False,
        skip=0,
        limit=50,
    )
    drill_elapsed = time.perf_counter() - started
    assert drill.count == assigned_total
    assert drill.totals.headcount == assigned_total
    assert len(drill.data) == 50
    assert drill_elapsed < BUDGET_SECONDS, f"cost drill-down took {drill_elapsed:.3f}s"

    started = time.perf_counter()
    unassigned_drill = cost_stats_service.list_cost_stat_employees(
        db,
        company_id=company.id,
        month=MONTH,
        cost_org_id=None,
        include_descendants=True,
        unassigned=True,
        skip=0,
        limit=50,
    )
    unassigned_elapsed = time.perf_counter() - started
    assert unassigned_drill.count == unassigned_total
    assert unassigned_drill.totals.gross == "10000.00"
    assert unassigned_elapsed < BUDGET_SECONDS, (
        f"unassigned drill-down took {unassigned_elapsed:.3f}s"
    )
