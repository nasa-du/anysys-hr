"""Query-count guard for the payroll result list (spec 18.9).

The list must batch-load values for the whole filtered set and never issue a
query per row. The same guard compares a one-row filtered set with a
twenty-row filtered set: the SELECT count must not grow.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date

from sqlalchemy import event
from sqlmodel import Session

from app.enums import (
    ContractType,
    PayrollCalcRunStatus,
    PayrollCalcRunTrigger,
    PayrollMonthStatus,
)
from app.models import Employee, PayrollCalcRun, PayrollResult, get_datetime_utc
from app.services.payroll import results as result_service
from tests.utils.factories import (
    create_company,
    create_department,
    create_employee,
    create_position,
)
from tests.utils.payroll_factories import create_calc_scheme, create_payroll_month

MONTH = date(2026, 9, 1)
EMPLOYEES = 20


@contextmanager
def _count_selects(session: Session) -> Iterator[list[str]]:
    statements: list[str] = []
    engine = session.get_bind()

    def before_cursor_execute(
        conn: object,
        cursor: object,
        statement: str,
        parameters: object,
        context: object,
        executemany: bool,
    ) -> None:
        del conn, cursor, parameters, context, executemany
        if statement.lstrip().upper().startswith("SELECT"):
            statements.append(statement)

    event.listen(engine, "before_cursor_execute", before_cursor_execute)
    try:
        yield statements
    finally:
        event.remove(engine, "before_cursor_execute", before_cursor_execute)


def _seed(db: Session) -> tuple[object, list[Employee]]:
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
    db.commit()
    employees = [
        create_employee(
            db,
            dept=department,
            position=position,
            employee_no=f"E{index:04d}",
            name=f"员工{index}",
            hire_date=date(2025, 1, 1),
            contract_type=ContractType.FULL_TIME,
        )
        for index in range(1, EMPLOYEES + 1)
    ]
    dept_path = [
        {
            "id": str(department.id),
            "code": department.dept_code,
            "name": department.dept_name,
        }
    ]
    db.add_all(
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
    )
    db.commit()
    return company, employees


def test_list_statement_count_does_not_grow_with_the_filtered_set(db: Session) -> None:
    company, employees = _seed(db)
    # Warm the session's identity map; the measured calls must not differ
    # because the first one pays for loading expired seed objects.
    result_service.list_results(
        db,
        company_id=company.id,
        month=MONTH,
        filters=result_service.ResultFilters(keyword="E00"),
        skip=0,
        limit=50,
    )

    with _count_selects(db) as one_row:
        page = result_service.list_results(
            db,
            company_id=company.id,
            month=MONTH,
            filters=result_service.ResultFilters(keyword=employees[0].employee_no),
            skip=0,
            limit=50,
        )
    with _count_selects(db) as all_rows:
        full = result_service.list_results(
            db,
            company_id=company.id,
            month=MONTH,
            filters=result_service.ResultFilters(keyword="E00"),
            skip=0,
            limit=50,
        )

    assert page.count == 1
    assert full.count == EMPLOYEES
    assert len(one_row) == len(all_rows), (
        f"list issued {len(one_row)} SELECT statements for one row and "
        f"{len(all_rows)} for {EMPLOYEES} rows"
    )
