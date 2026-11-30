"""Cost statistics and budget alerts contract (spec 11 and 12.3.14).

Seams: ``GET /api/v1/payroll/cost-stats/`` and
``GET /api/v1/payroll/cost-stats/employees/``. The tests drive the real
calculation and payment path so the report reads the same frozen cost-center
paths as the payroll list. The tree rolls descendants up inclusively, frozen
paths place and name rows, current active centers without results stay as zero
rows, and unassigned spend is included in the company totals but never in a
budget or rate.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, col, select

from app.core.config import settings
from app.enums import (
    PayrollCalcRunStatus,
    PayrollCalcRunTrigger,
    PayrollMonthStatus,
    PayrollResultSource,
)
from app.models import (
    Company,
    CostCenter,
    Department,
    Employee,
    PayrollCalcRun,
    PayrollMonth,
    PayrollResult,
    PayrollResultValue,
    SalaryFieldDef,
    get_datetime_utc,
)
from app.services.payroll.common import current_payroll_month
from tests.payroll.calc_fixtures import (
    add_monthly_inputs,
    create_config_bundle,
    create_scope_employee,
    lock_attendance,
)
from tests.utils.factories import (
    create_company,
    create_cost_center,
    create_department,
    create_employee,
    create_position,
)
from tests.utils.payroll_factories import (
    create_calc_scheme,
    create_payroll_month,
)

MONTH = "2026-09"
MONTH_DATE = date(2026, 9, 1)
API = f"{settings.API_V1_STR}/payroll"
AMOUNT_KEYS = ("gross", "social_this", "tax", "net")


def _url(path: str) -> str:
    return f"{API}{path}"


def _stats(
    client: TestClient,
    headers: dict[str, str],
    company_id: uuid.UUID,
    month: str = MONTH,
) -> Any:
    return client.get(
        _url("/cost-stats/"),
        headers=headers,
        params={"company_id": str(company_id), "month": month},
    )


def _drill(
    client: TestClient,
    headers: dict[str, str],
    company_id: uuid.UUID,
    month: str = MONTH,
    **params: Any,
) -> Any:
    return client.get(
        _url("/cost-stats/employees/"),
        headers=headers,
        params={"company_id": str(company_id), "month": month, **params},
    )


def _results(
    client: TestClient,
    headers: dict[str, str],
    company_id: uuid.UUID,
    *,
    month: str = MONTH,
    **params: Any,
) -> dict[str, Any]:
    response = client.get(
        _url("/results/"),
        headers=headers,
        params={
            "company_id": str(company_id),
            "month": month,
            "limit": 200,
            **params,
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def _sum_results(body: dict[str, Any], keys: tuple[str, ...]) -> dict[str, Decimal]:
    totals = {key: Decimal("0") for key in keys}
    for row in body["data"]:
        for key in keys:
            totals[key] += Decimal(row["values"][key])
    return totals


def _calculate(
    client: TestClient,
    headers: dict[str, str],
    company_id: uuid.UUID,
    month: str = MONTH,
) -> Any:
    return client.post(
        _url(f"/months/{month}/calculate"),
        headers=headers,
        params={"company_id": str(company_id)},
    )


@dataclass(frozen=True)
class CostWorkbench:
    company_id: uuid.UUID
    root: CostCenter
    child: CostCenter
    leaf: CostCenter
    empty_root: CostCenter
    employees: list[Employee]


@pytest.fixture
def workbench(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> Iterator[CostWorkbench]:
    """Four employees across a three-level cost tree plus an empty root."""
    bundle = create_config_bundle(db)
    root = create_cost_center(
        db,
        company=bundle.company,
        cost_org_code="KROOT",
        cost_org_name="生产成本中心",
        budget=Decimal("1000000.00"),
        order_no=0,
    )
    child = create_cost_center(
        db,
        company=bundle.company,
        parent=root,
        cost_org_code="KCHILD",
        cost_org_name="一车间",
        budget=Decimal("0.00"),
        order_no=0,
    )
    leaf = create_cost_center(
        db,
        company=bundle.company,
        parent=child,
        cost_org_code="KLEAF",
        cost_org_name="一组",
        budget=Decimal("0.00"),
        order_no=0,
    )
    empty_root = create_cost_center(
        db,
        company=bundle.company,
        cost_org_code="KEMPTY",
        cost_org_name="待启用成本中心",
        budget=Decimal("3000.00"),
        order_no=1,
    )
    employees = [
        create_scope_employee(
            db,
            bundle,
            employee_no="E0001",
            employee_name="张三",
            cost_org=leaf,
            hire_date=date(2025, 1, 1),
        ),
        create_scope_employee(
            db,
            bundle,
            employee_no="E0002",
            employee_name="李四",
            cost_org=child,
            hire_date=date(2025, 1, 1),
        ),
        create_scope_employee(
            db,
            bundle,
            employee_no="E0003",
            employee_name="王五",
            cost_org=root,
            hire_date=date(2025, 1, 1),
        ),
        create_scope_employee(
            db,
            bundle,
            employee_no="E0004",
            employee_name="赵六",
            cost_org=None,
            hire_date=date(2025, 1, 1),
        ),
    ]
    add_monthly_inputs(
        db,
        company_id=bundle.company.id,
        month=MONTH_DATE,
        employees=employees,
    )
    lock_attendance(db, company=bundle.company, month=MONTH_DATE, employees=employees)
    response = _calculate(client, superuser_token_headers, bundle.company.id)
    assert response.status_code == 200, response.text
    yield CostWorkbench(
        company_id=bundle.company.id,
        root=root,
        child=child,
        leaf=leaf,
        empty_root=empty_root,
        employees=employees,
    )


def _assert_row_matches_results(
    client: TestClient,
    headers: dict[str, str],
    company_id: uuid.UUID,
    row: dict[str, Any],
) -> None:
    body = _results(
        client,
        headers,
        company_id,
        cost_org_id=row["cost_org_id"],
        include_descendants="true",
    )
    assert row["headcount"] == body["count"], row["cost_org_name"]
    totals = _sum_results(body, AMOUNT_KEYS)
    for key in AMOUNT_KEYS:
        assert Decimal(row[key]) == totals[key], (row["cost_org_name"], key)


def test_current_month_builds_an_inclusive_frozen_tree_and_company_kpis(
    client: TestClient,
    superuser_token_headers: dict[str, str],
    workbench: CostWorkbench,
) -> None:
    response = _stats(client, superuser_token_headers, workbench.company_id)
    assert response.status_code == 200, response.text
    body = response.json()

    assert body["company_id"] == str(workbench.company_id)
    assert body["month"] == MONTH
    assert body["status"] == "calculated"
    assert body["data_source"] == "current"
    assert body["snapshot_version"] is None
    assert body["calc_run_id"] is not None
    assert body["needs_recalc"] is False
    assert body["latest_run_failed"] is False
    assert body["config_stale"] is False
    assert body["generated_at"]

    rows = body["data"]
    assert [row["cost_org_code"] for row in rows] == [
        "KROOT",
        "KCHILD",
        "KLEAF",
        "KEMPTY",
    ]
    assert [row["level"] for row in rows] == [1, 2, 3, 1]
    assert [row["headcount"] for row in rows] == [3, 2, 1, 0]
    for row in rows:
        _assert_row_matches_results(
            client, superuser_token_headers, workbench.company_id, row
        )

    # A current active center without results is a zero row with its budget.
    empty = rows[3]
    assert empty["gross"] == "0.00"
    assert empty["budget"] == "3000.00"
    assert empty["execution_rate"] == "0.0"
    assert empty["status"] == "normal"
    assert empty["is_active"] is True
    assert empty["is_deleted"] is False

    # A zero budget is 未设预算: no rate and no three-state warning.
    child = rows[1]
    assert child["budget"] == "0.00"
    assert child["execution_rate"] is None
    assert child["status"] == "none"

    unassigned = body["unassigned"]
    assert unassigned is not None
    assert unassigned["headcount"] == 1
    unassigned_results = _results(
        client, superuser_token_headers, workbench.company_id, unassigned="true"
    )
    assert unassigned_results["count"] == 1
    unassigned_totals = _sum_results(unassigned_results, AMOUNT_KEYS)
    for key in AMOUNT_KEYS:
        assert Decimal(unassigned[key]) == unassigned_totals[key]

    kpis = body["company_kpis"]
    all_results = _results(client, superuser_token_headers, workbench.company_id)
    assert all_results["count"] == 4
    assert kpis["headcount"] == 4
    company_totals = _sum_results(all_results, AMOUNT_KEYS)
    for key in AMOUNT_KEYS:
        assert Decimal(kpis[key]) == company_totals[key]

    # Company budget is the sum of root budgets; unassigned is not budgeted.
    assert Decimal(kpis["budget"]) == Decimal("1003000.00")
    root_results = _results(
        client,
        superuser_token_headers,
        workbench.company_id,
        cost_org_id=str(workbench.root.id),
        include_descendants="true",
    )
    root_gross = _sum_results(root_results, AMOUNT_KEYS)["gross"]
    assert root_results["count"] == 3
    expected_rate = (root_gross / Decimal("1003000.00") * 100).quantize(Decimal("0.1"))
    assert Decimal(kpis["execution_rate"]) == expected_rate
    assert kpis["alert_count"] == 0
    assert kpis["over_count"] == 0
    assert kpis["warn_count"] == 0
    assert kpis["uncovered_root_count"] == 0
    # Company gross includes unassigned while the consolidated rate does not.
    assert Decimal(kpis["gross"]) == company_totals["gross"]
    assert company_totals["gross"] == root_gross + unassigned_totals["gross"]


@dataclass(frozen=True)
class DirectWorkbench:
    company: Company
    month: PayrollMonth
    run: PayrollCalcRun
    dept: Department
    position: Any
    scheme: Any
    field_ids: dict[str, uuid.UUID]


def _direct_workbench(db: Session) -> DirectWorkbench:
    """A calculated month with result rows written directly for exact amounts."""
    company = create_company(db, company_name="成本测试公司")
    dept = create_department(db, company=company, dept_code="DROOT", dept_name="总部")
    position = create_position(db, company=company, dept=dept)
    scheme = create_calc_scheme(db, company=company)
    month = create_payroll_month(
        db,
        company=company,
        month=MONTH_DATE,
        status=PayrollMonthStatus.CALCULATED,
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
    db.refresh(run)
    field_ids = {
        row.field_key: row.id
        for row in db.exec(
            select(SalaryFieldDef).where(col(SalaryFieldDef.field_key).in_(AMOUNT_KEYS))
        ).all()
    }
    assert set(field_ids) == set(AMOUNT_KEYS)
    return DirectWorkbench(
        company=company,
        month=month,
        run=run,
        dept=dept,
        position=position,
        scheme=scheme,
        field_ids=field_ids,
    )


def _center(
    db: Session,
    bench: DirectWorkbench,
    *,
    code: str,
    budget: str,
    warn_pct: int = 85,
    order_no: int = 0,
    parent: CostCenter | None = None,
) -> CostCenter:
    return create_cost_center(
        db,
        company=bench.company,
        cost_org_code=code,
        cost_org_name=f"中心{code}",
        budget=Decimal(budget),
        warn_pct=warn_pct,
        order_no=order_no,
        parent=parent,
    )


def _add_direct_result(
    db: Session,
    bench: DirectWorkbench,
    *,
    employee_no: str,
    centers: list[CostCenter],
    gross: str,
    social_this: str = "-1.00",
    tax: str = "-1.00",
) -> Employee:
    employee = create_employee(
        db,
        dept=bench.dept,
        position=bench.position,
        employee_no=employee_no,
        name=f"员工{employee_no}",
        hire_date=date(2025, 1, 1),
    )
    path = [
        {
            "id": str(center.id),
            "code": center.cost_org_code,
            "name": center.cost_org_name,
        }
        for center in centers
    ]
    leaf = centers[-1] if centers else None
    result = PayrollResult(
        payroll_month_id=bench.month.id,
        calc_run_id=bench.run.id,
        company_id=bench.company.id,
        employee_id=employee.id,
        position_id=bench.position.id,
        dept_id=bench.dept.id,
        cost_org_id=leaf.id if leaf is not None else None,
        calc_scheme_id=bench.scheme.id,
        position_code=bench.position.position_code,
        position_name=bench.position.position_name,
        dept_code=bench.dept.dept_code,
        dept_name=bench.dept.dept_name,
        cost_org_code=leaf.cost_org_code if leaf is not None else None,
        cost_org_name=leaf.cost_org_name if leaf is not None else None,
        dept_path=[
            {
                "id": str(bench.dept.id),
                "code": bench.dept.dept_code,
                "name": bench.dept.dept_name,
            }
        ],
        cost_org_path=path,
        attendance_source={},
    )
    db.add(result)
    db.flush()
    gross_value = Decimal(gross)
    social_value = Decimal(social_this)
    tax_value = Decimal(tax)
    amounts = {
        "gross": gross_value,
        "social_this": social_value,
        "tax": tax_value,
        "net": gross_value + social_value + tax_value,
    }
    for key, value in amounts.items():
        db.add(
            PayrollResultValue(
                result_id=result.id,
                field_def_id=bench.field_ids[key],
                value=value,
                source=PayrollResultSource.FORMULA,
                produced_by_run_id=bench.run.id,
            )
        )
    db.commit()
    return employee


def test_budget_states_compare_unrounded_gross_and_honor_warn_pct(
    client: TestClient,
    superuser_token_headers: dict[str, str],
    db: Session,
) -> None:
    bench = _direct_workbench(db)
    centers = {
        "KEXACT": _center(db, bench, code="KEXACT", budget="100.00", order_no=0),
        "KWARN100": _center(
            db, bench, code="KWARN100", budget="100.00", warn_pct=100, order_no=1
        ),
        "KATWARN": _center(
            db, bench, code="KATWARN", budget="100.00", warn_pct=50, order_no=2
        ),
        "KBELOW": _center(
            db, bench, code="KBELOW", budget="100.00", warn_pct=50, order_no=3
        ),
        "KZERO": _center(db, bench, code="KZERO", budget="100.00", order_no=4),
        "KNONE": _center(db, bench, code="KNONE", budget="0.00", order_no=5),
        "KEMPTY2": _center(db, bench, code="KEMPTY2", budget="100.00", order_no=6),
    }
    _add_direct_result(
        db,
        bench,
        employee_no="E0001",
        centers=[centers["KEXACT"]],
        gross="100.000",
    )
    _add_direct_result(
        db,
        bench,
        employee_no="E0002",
        centers=[centers["KWARN100"]],
        gross="99.999",
    )
    _add_direct_result(
        db,
        bench,
        employee_no="E0003",
        centers=[centers["KATWARN"]],
        gross="50.000",
    )
    _add_direct_result(
        db,
        bench,
        employee_no="E0004",
        centers=[centers["KBELOW"]],
        gross="49.999",
    )
    _add_direct_result(
        db,
        bench,
        employee_no="E0005",
        centers=[centers["KZERO"]],
        gross="0.00",
    )
    _add_direct_result(
        db,
        bench,
        employee_no="E0006",
        centers=[centers["KNONE"]],
        gross="10.00",
    )

    response = _stats(client, superuser_token_headers, bench.company.id)
    assert response.status_code == 200, response.text
    body = response.json()
    rows = {row["cost_org_code"]: row for row in body["data"]}

    # Exactly 100% is over budget.
    assert rows["KEXACT"]["status"] == "over"
    assert rows["KEXACT"]["execution_rate"] == "100.0"

    # 99.999% is below 100: warn_pct = 100 never produces near-warning, and
    # the unrounded comparison is not the displayed one-decimal rate.
    assert rows["KWARN100"]["status"] == "normal"
    assert rows["KWARN100"]["execution_rate"] == "100.0"

    # The warning boundary itself is inclusive, and just below it is normal.
    assert rows["KATWARN"]["status"] == "warn"
    assert rows["KATWARN"]["execution_rate"] == "50.0"
    assert rows["KBELOW"]["status"] == "normal"
    assert rows["KBELOW"]["execution_rate"] == "50.0"

    # Zero gross still compares normally; a zero budget is 未设预算.
    assert rows["KZERO"]["status"] == "normal"
    assert rows["KZERO"]["execution_rate"] == "0.0"
    assert rows["KNONE"]["budget"] == "0.00"
    assert rows["KNONE"]["execution_rate"] is None
    assert rows["KNONE"]["status"] == "none"
    assert rows["KNONE"]["budget_uncovered"] is True
    assert rows["KEMPTY2"]["headcount"] == 0
    assert rows["KEMPTY2"]["status"] == "normal"
    assert rows["KEMPTY2"]["execution_rate"] == "0.0"

    kpis = body["company_kpis"]
    assert Decimal(kpis["budget"]) == Decimal("600.00")
    assert Decimal(kpis["gross"]) == Decimal("310.00")
    assert kpis["execution_rate"] == "51.7"
    assert kpis["alert_count"] == 2
    assert kpis["over_count"] == 1
    assert kpis["warn_count"] == 1
    assert kpis["uncovered_root_count"] == 1


def test_deleted_inactive_and_moved_centers_follow_frozen_paths(
    client: TestClient,
    superuser_token_headers: dict[str, str],
    db: Session,
) -> None:
    bench = _direct_workbench(db)
    root = _center(db, bench, code="KROOT", budget="1000.00", order_no=0)
    child = _center(db, bench, code="KCHILD", budget="0.00", order_no=0, parent=root)
    inactive = _center(
        db,
        bench,
        code="KINACTIVE",
        budget="500.00",
        order_no=1,
        parent=root,
    )
    inactive.is_active = False
    db.add(inactive)
    db.commit()
    moved = _center(db, bench, code="KMOVED", budget="200.00", order_no=2, parent=child)
    deleted = _center(
        db, bench, code="KDELETED", budget="900.00", order_no=3, parent=child
    )
    hidden = _center(
        db,
        bench,
        code="KHIDDEN",
        budget="100.00",
        order_no=4,
        parent=root,
    )
    hidden.is_active = False
    db.add(hidden)
    db.commit()
    # Inactive roots without results are hidden from the tree, but their
    # current budget still counts toward the company budget definition.
    hidden_root = _center(db, bench, code="KHIDDENROOT", budget="700.00", order_no=5)
    hidden_root.is_active = False
    db.add(hidden_root)
    db.commit()

    _add_direct_result(
        db,
        bench,
        employee_no="E0001",
        centers=[root, inactive],
        gross="100.00",
    )
    _add_direct_result(
        db,
        bench,
        employee_no="E0002",
        centers=[root, child, moved],
        gross="200.00",
    )
    _add_direct_result(
        db,
        bench,
        employee_no="E0003",
        centers=[root, child, deleted],
        gross="300.00",
    )

    # After calculation: a move, a rename, and a physical delete never rewrite
    # the month's frozen attribution.
    moved.parent_id = None
    moved.cost_org_name = "改名后的中心"
    db.add(moved)
    db.delete(deleted)
    db.commit()

    response = _stats(client, superuser_token_headers, bench.company.id)
    assert response.status_code == 200, response.text
    rows = response.json()["data"]
    assert [row["cost_org_code"] for row in rows] == [
        "KROOT",
        "KCHILD",
        "KMOVED",
        "KDELETED",
        "KINACTIVE",
    ]
    assert [row["level"] for row in rows] == [1, 2, 3, 3, 2]
    by_code = {row["cost_org_code"]: row for row in rows}

    # The moved center stays under its frozen parent and frozen name; it is
    # not duplicated at its current position.
    assert by_code["KMOVED"]["cost_org_name"] == "中心KMOVED"
    assert by_code["KMOVED"]["parent_id"] == str(child.id)
    assert by_code["KMOVED"]["budget"] == "200.00"
    assert by_code["KMOVED"]["is_active"] is True

    # A deleted center appears only because the frozen path includes it, with
    # no current configuration and therefore no budget or alert.
    assert by_code["KDELETED"]["is_deleted"] is True
    assert by_code["KDELETED"]["is_active"] is False
    assert by_code["KDELETED"]["budget"] is None
    assert by_code["KDELETED"]["warn_pct"] is None
    assert by_code["KDELETED"]["status"] == "none"
    assert by_code["KDELETED"]["execution_rate"] is None

    # An inactive center with results keeps its current budget and threshold.
    assert by_code["KINACTIVE"]["is_active"] is False
    assert by_code["KINACTIVE"]["is_deleted"] is False
    assert by_code["KINACTIVE"]["budget"] == "500.00"
    assert by_code["KINACTIVE"]["execution_rate"] == "20.0"
    assert by_code["KINACTIVE"]["status"] == "normal"

    # An inactive center without results is hidden.
    assert "KHIDDEN" not in by_code
    assert "KHIDDENROOT" not in by_code

    kpis = response.json()["company_kpis"]
    assert Decimal(kpis["gross"]) == Decimal("600.00")
    # Company budget is the sum of every current root budget (parent_id NULL):
    # the frozen root (1000), the moved center that is now a root (200), and
    # the inactive root hidden from the row set (700). The deleted center has
    # no current configuration and contributes nothing.
    assert Decimal(kpis["budget"]) == Decimal("1900.00")
    assert kpis["execution_rate"] == "31.6"


def test_current_active_centers_without_results_are_zero_rows(
    client: TestClient,
    superuser_token_headers: dict[str, str],
    db: Session,
) -> None:
    bench = _direct_workbench(db)
    _center(db, bench, code="KROOT", budget="1000.00", order_no=0)
    _center(db, bench, code="KZERO", budget="0.00", order_no=1)
    _center(db, bench, code="KBUDGET", budget="300.00", order_no=2)
    # A center created after the selected month is a zero row too; the page
    # states that the tree and budgets are current configuration.
    _center(db, bench, code="KNEW", budget="100.00", order_no=3)

    response = _stats(client, superuser_token_headers, bench.company.id)
    assert response.status_code == 200, response.text
    body = response.json()
    rows = {row["cost_org_code"]: row for row in body["data"]}
    assert list(rows) == ["KROOT", "KZERO", "KBUDGET", "KNEW"]
    for row in rows.values():
        assert row["headcount"] == 0
        assert row["gross"] == "0.00"
        assert row["social_this"] == "0.00"
        assert row["tax"] == "0.00"
        assert row["net"] == "0.00"
        assert row["budget_uncovered"] is False
    assert rows["KZERO"]["budget"] == "0.00"
    assert rows["KZERO"]["status"] == "none"
    assert rows["KBUDGET"]["execution_rate"] == "0.0"
    assert rows["KBUDGET"]["status"] == "normal"
    assert rows["KNEW"]["execution_rate"] == "0.0"

    kpis = body["company_kpis"]
    assert kpis["headcount"] == 0
    assert Decimal(kpis["gross"]) == Decimal("0.00")
    assert Decimal(kpis["budget"]) == Decimal("1400.00")
    assert kpis["execution_rate"] == "0.0"
    assert body["unassigned"] is None


def _action(
    client: TestClient,
    headers: dict[str, str],
    action: str,
    *,
    company_id: uuid.UUID,
    body: dict[str, Any] | None = None,
    month: str = MONTH,
) -> Any:
    return client.post(
        _url(f"/months/{month}/{action}"),
        headers=headers,
        params={"company_id": str(company_id)},
        json=body,
    )


def test_no_successful_run_returns_an_empty_table_plus_status(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    company = create_company(db)
    response = _stats(client, superuser_token_headers, company.id)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "draft"
    assert body["data_source"] == "none"
    assert body["snapshot_version"] is None
    assert body["calc_run_id"] is None
    assert body["data"] == []
    assert body["unassigned"] is None
    kpis = body["company_kpis"]
    assert kpis["headcount"] == 0
    assert kpis["budget"] is None
    assert kpis["execution_rate"] is None
    for key in AMOUNT_KEYS:
        assert Decimal(kpis[key]) == Decimal("0.00")

    drill = _drill(client, superuser_token_headers, company.id)
    assert drill.status_code == 200, drill.text
    drill_body = drill.json()
    assert drill_body["status"] == "draft"
    assert drill_body["data_source"] == "none"
    assert drill_body["data"] == []
    assert drill_body["count"] == 0
    assert drill_body["totals"]["headcount"] == 0
    for key in AMOUNT_KEYS:
        assert Decimal(drill_body["totals"][key]) == Decimal("0.00")


def test_paid_month_reads_the_latest_snapshot_but_current_budgets(
    client: TestClient,
    superuser_token_headers: dict[str, str],
    workbench: CostWorkbench,
    db: Session,
) -> None:
    current = _stats(client, superuser_token_headers, workbench.company_id).json()
    current_root = next(
        row for row in current["data"] if row["cost_org_code"] == "KROOT"
    )
    frozen_root_gross = Decimal(current_root["gross"])

    assert (
        _action(
            client,
            superuser_token_headers,
            "confirm",
            company_id=workbench.company_id,
        ).status_code
        == 200
    )
    paid = _action(
        client,
        superuser_token_headers,
        "pay",
        company_id=workbench.company_id,
    )
    assert paid.status_code == 200, paid.text

    # Current rows may be rewritten after payment; official reads must not.
    db.expire_all()
    gross = db.exec(
        select(SalaryFieldDef).where(col(SalaryFieldDef.field_key) == "gross")
    ).one()
    for value in db.exec(
        select(PayrollResultValue).where(
            col(PayrollResultValue.field_def_id) == gross.id
        )
    ).all():
        value.value = Decimal("777.00")
        db.add(value)
    root = db.get(CostCenter, workbench.root.id)
    assert root is not None
    # Budgets are current configuration and apply to every month; renaming the
    # center must not rewrite the frozen path.
    root.budget = frozen_root_gross
    root.cost_org_name = "改名后的生产成本中心"
    db.add(root)
    company = db.get(Company, workbench.company_id)
    assert company is not None
    company.company_name = "改名后的公司"
    db.add(company)
    db.commit()

    response = _stats(client, superuser_token_headers, workbench.company_id)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "paid"
    assert body["data_source"] == "snapshot"
    assert body["snapshot_version"] == 1
    assert body["paid_at"] is not None
    assert body["calc_run_id"] is None
    # The paid report is self-contained: the company name is the snapshot's
    # frozen value, not the current company record.
    assert body["company_name"] == "荣新建设"
    assert body["needs_recalc"] is False
    assert body["latest_run_failed"] is False
    assert body["config_stale"] is False
    assert [row["cost_org_name"] for row in body["data"]] == [
        "生产成本中心",
        "一车间",
        "一组",
        "待启用成本中心",
    ]
    root_row = next(row for row in body["data"] if row["cost_org_code"] == "KROOT")
    assert Decimal(root_row["gross"]) == frozen_root_gross
    assert Decimal(root_row["budget"]) == frozen_root_gross
    assert root_row["execution_rate"] == "100.0"
    assert root_row["status"] == "over"
    assert body["data"][1:] == current["data"][1:]

    drill = _drill(
        client,
        superuser_token_headers,
        workbench.company_id,
        cost_org_id=str(workbench.root.id),
        include_descendants="true",
    )
    assert drill.status_code == 200, drill.text
    drill_body = drill.json()
    assert drill_body["data_source"] == "snapshot"
    assert drill_body["snapshot_version"] == 1
    assert drill_body["count"] == 3
    assert [row["employee_no"] for row in drill_body["data"]] == [
        "E0001",
        "E0002",
        "E0003",
    ]
    # Snapshot amounts win over the rewritten current values.
    assert Decimal(drill_body["data"][0]["gross"]) != Decimal("777.00")


def test_unlocked_paid_month_reads_current_results_and_reports_the_snapshot(
    client: TestClient,
    superuser_token_headers: dict[str, str],
    workbench: CostWorkbench,
    db: Session,
) -> None:
    assert (
        _action(
            client,
            superuser_token_headers,
            "confirm",
            company_id=workbench.company_id,
        ).status_code
        == 200
    )
    assert (
        _action(
            client,
            superuser_token_headers,
            "pay",
            company_id=workbench.company_id,
        ).status_code
        == 200
    )
    assert (
        _action(
            client,
            superuser_token_headers,
            "unlock",
            company_id=workbench.company_id,
            body={"reason": "修正错误"},
        ).status_code
        == 200
    )

    db.expire_all()
    gross = db.exec(
        select(SalaryFieldDef).where(col(SalaryFieldDef.field_key) == "gross")
    ).one()
    for value in db.exec(
        select(PayrollResultValue).where(
            col(PayrollResultValue.field_def_id) == gross.id
        )
    ).all():
        value.value = Decimal("777.00")
        db.add(value)
    db.commit()

    response = _stats(client, superuser_token_headers, workbench.company_id)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "confirmed"
    assert body["data_source"] == "current"
    assert body["snapshot_version"] == 1
    assert body["calc_run_id"] is not None
    assert body["needs_recalc"] is False
    assert body["latest_run_failed"] is False
    root_row = next(row for row in body["data"] if row["cost_org_code"] == "KROOT")
    assert Decimal(root_row["gross"]) == Decimal("2331.00")
    assert Decimal(body["unassigned"]["gross"]) == Decimal("777.00")


def test_draft_with_old_results_marks_needs_recalc(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    bench = _direct_workbench(db)
    root = _center(db, bench, code="KROOT", budget="1000.00")
    _add_direct_result(
        db,
        bench,
        employee_no="E0001",
        centers=[root],
        gross="100.00",
    )
    bench.month.status = PayrollMonthStatus.DRAFT
    db.add(bench.month)
    db.commit()

    response = _stats(client, superuser_token_headers, bench.company.id)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "draft"
    assert body["data_source"] == "current"
    assert body["needs_recalc"] is True
    assert body["data"][0]["gross"] == "100.00"


def test_current_source_carries_config_stale_badge(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    bench = _direct_workbench(db)
    root = _center(db, bench, code="KROOT", budget="1000.00")
    _add_direct_result(
        db,
        bench,
        employee_no="E0001",
        centers=[root],
        gross="100.00",
    )
    # config_stale is a current-month badge; historical months freeze their
    # configuration and never show it.
    current_month = current_payroll_month()
    bench.month.month = current_month
    bench.month.config_stale = True
    db.add(bench.month)
    db.commit()

    response = _stats(
        client,
        superuser_token_headers,
        bench.company.id,
        month=current_month.strftime("%Y-%m"),
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["data_source"] == "current"
    assert body["config_stale"] is True
    # A current-month configuration change also marks the run as needing
    # recalculation; both badges are derived from the month contract.
    assert body["needs_recalc"] is True


def test_cost_stats_endpoints_require_login(client: TestClient, db: Session) -> None:
    company = create_company(db)
    assert _stats(client, {}, company.id).status_code == 401
    assert _drill(client, {}, company.id).status_code == 401


def test_unknown_company_returns_404(
    client: TestClient, superuser_token_headers: dict[str, str]
) -> None:
    unknown = uuid.uuid4()
    response = _stats(client, superuser_token_headers, unknown)
    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "not_found"
    drill = _drill(client, superuser_token_headers, unknown)
    assert drill.status_code == 404
    assert drill.json()["detail"]["code"] == "not_found"


def test_drilldown_lists_employees_with_frozen_attribution_and_four_amounts(
    client: TestClient,
    superuser_token_headers: dict[str, str],
    workbench: CostWorkbench,
) -> None:
    stats = _stats(client, superuser_token_headers, workbench.company_id).json()
    root_row = next(row for row in stats["data"] if row["cost_org_code"] == "KROOT")
    all_results = _results(client, superuser_token_headers, workbench.company_id)
    by_employee_no = {
        row["employee"]["employee_no"]: row for row in all_results["data"]
    }

    response = _drill(
        client,
        superuser_token_headers,
        workbench.company_id,
        cost_org_id=str(workbench.root.id),
        include_descendants="true",
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["data_source"] == "current"
    assert body["count"] == 3
    assert [row["employee_no"] for row in body["data"]] == [
        "E0001",
        "E0002",
        "E0003",
    ]
    assert [row["employee_name"] for row in body["data"]] == [
        "张三",
        "李四",
        "王五",
    ]
    assert [len(row["cost_org_path"]) for row in body["data"]] == [3, 2, 1]
    assert [row["cost_org_name"] for row in body["data"]] == [
        "一组",
        "一车间",
        "生产成本中心",
    ]
    for row in body["data"]:
        expected = by_employee_no[row["employee_no"]]
        assert row["dept_code"] == expected["attribution"]["dept_code"]
        assert row["dept_name"] == expected["attribution"]["dept_name"]
        assert row["position_name"] == expected["attribution"]["position_name"]
        for key in AMOUNT_KEYS:
            assert Decimal(row[key]) == Decimal(expected["values"][key])
    for key in AMOUNT_KEYS:
        assert Decimal(body["totals"][key]) == Decimal(root_row[key])
    assert body["totals"]["headcount"] == root_row["headcount"]

    # Totals cover the whole filtered set, not only the returned page.
    page = _drill(
        client,
        superuser_token_headers,
        workbench.company_id,
        cost_org_id=str(workbench.root.id),
        include_descendants="true",
        skip=1,
        limit=1,
    )
    assert page.status_code == 200, page.text
    page_body = page.json()
    assert page_body["count"] == 3
    assert [row["employee_no"] for row in page_body["data"]] == ["E0002"]
    assert page_body["totals"] == body["totals"]

    # Exact (non-descendant) matching uses the frozen leaf attribution.
    exact = _drill(
        client,
        superuser_token_headers,
        workbench.company_id,
        cost_org_id=str(workbench.root.id),
        include_descendants="false",
    )
    assert exact.status_code == 200, exact.text
    assert [row["employee_no"] for row in exact.json()["data"]] == ["E0003"]

    leaf = _drill(
        client,
        superuser_token_headers,
        workbench.company_id,
        cost_org_id=str(workbench.leaf.id),
    )
    assert leaf.status_code == 200, leaf.text
    assert [row["employee_no"] for row in leaf.json()["data"]] == ["E0001"]

    unassigned = _drill(
        client,
        superuser_token_headers,
        workbench.company_id,
        unassigned="true",
    )
    assert unassigned.status_code == 200, unassigned.text
    unassigned_body = unassigned.json()
    assert unassigned_body["count"] == 1
    assert unassigned_body["data"][0]["employee_no"] == "E0004"
    assert unassigned_body["data"][0]["cost_org_id"] is None
    assert unassigned_body["data"][0]["cost_org_name"] is None
    assert unassigned_body["data"][0]["cost_org_path"] == []
    assert Decimal(unassigned_body["totals"]["gross"]) == Decimal(
        stats["unassigned"]["gross"]
    )

    conflict = _drill(
        client,
        superuser_token_headers,
        workbench.company_id,
        cost_org_id=str(workbench.root.id),
        unassigned="true",
    )
    assert conflict.status_code == 409
    detail = conflict.json()["detail"]
    assert detail["code"] == "invalid_reference"
    assert detail["message"] == "不能同时筛选成本中心和未分配"


def test_drilldown_uses_frozen_paths_after_a_transfer(
    client: TestClient,
    superuser_token_headers: dict[str, str],
    workbench: CostWorkbench,
    db: Session,
) -> None:
    employee = db.get(Employee, workbench.employees[0].id)
    assert employee is not None
    old_cost_org_id = employee.cost_org_id
    employee.cost_org_id = workbench.empty_root.id
    employee.name = "改名后的张三"
    db.add(employee)
    db.commit()

    old_center = _drill(
        client,
        superuser_token_headers,
        workbench.company_id,
        cost_org_id=str(workbench.leaf.id),
    )
    assert old_center.status_code == 200, old_center.text
    old_body = old_center.json()
    assert old_body["count"] == 1
    assert old_body["data"][0]["employee_no"] == "E0001"
    # Current results take the employee name from the employee record but the
    # attribution from the frozen path.
    assert old_body["data"][0]["employee_name"] == "改名后的张三"
    assert old_body["data"][0]["cost_org_id"] == str(old_cost_org_id)
    assert old_body["data"][0]["cost_org_path"][-1]["id"] == str(workbench.leaf.id)

    new_center = _drill(
        client,
        superuser_token_headers,
        workbench.company_id,
        cost_org_id=str(workbench.empty_root.id),
    )
    assert new_center.status_code == 200, new_center.text
    assert new_center.json()["count"] == 0


def test_paid_drilldown_freezes_employee_identity_and_attribution(
    client: TestClient,
    superuser_token_headers: dict[str, str],
    workbench: CostWorkbench,
    db: Session,
) -> None:
    assert (
        _action(
            client,
            superuser_token_headers,
            "confirm",
            company_id=workbench.company_id,
        ).status_code
        == 200
    )
    assert (
        _action(
            client,
            superuser_token_headers,
            "pay",
            company_id=workbench.company_id,
        ).status_code
        == 200
    )

    db.expire_all()
    employee = db.get(Employee, workbench.employees[0].id)
    assert employee is not None
    employee.name = "发薪后改名"
    employee.cost_org_id = workbench.empty_root.id
    db.add(employee)
    db.commit()

    response = _drill(
        client,
        superuser_token_headers,
        workbench.company_id,
        cost_org_id=str(workbench.leaf.id),
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["data_source"] == "snapshot"
    assert body["count"] == 1
    row = body["data"][0]
    assert row["employee_no"] == "E0001"
    assert row["employee_name"] == "张三"
    assert row["cost_org_id"] == str(workbench.leaf.id)
    assert row["cost_org_path"][-1]["name"] == "一组"


def test_cost_stats_never_mixes_companies(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    first = _direct_workbench(db)
    first_root = _center(db, first, code="KROOT", budget="1000.00")
    _add_direct_result(
        db,
        first,
        employee_no="A0001",
        centers=[first_root],
        gross="100.00",
    )
    second = _direct_workbench(db)
    second_root = _center(db, second, code="KROOT", budget="500.00")
    _add_direct_result(
        db,
        second,
        employee_no="B0001",
        centers=[second_root],
        gross="200.00",
    )

    first_stats = _stats(client, superuser_token_headers, first.company.id).json()
    assert [row["cost_org_code"] for row in first_stats["data"]] == ["KROOT"]
    assert first_stats["company_id"] == str(first.company.id)
    assert Decimal(first_stats["company_kpis"]["gross"]) == Decimal("100.00")
    assert Decimal(first_stats["company_kpis"]["budget"]) == Decimal("1000.00")

    second_stats = _stats(client, superuser_token_headers, second.company.id).json()
    assert [
        row["employee_no"]
        for row in _drill(
            client,
            superuser_token_headers,
            second.company.id,
            cost_org_id=str(second_root.id),
        ).json()["data"]
    ] == ["B0001"]
    assert Decimal(second_stats["company_kpis"]["gross"]) == Decimal("200.00")
    assert Decimal(second_stats["company_kpis"]["budget"]) == Decimal("500.00")

    # A cost-center id from another company is indistinguishable from an empty
    # filter and never leaks that company's employees.
    cross = _drill(
        client,
        superuser_token_headers,
        first.company.id,
        cost_org_id=str(second_root.id),
    )
    assert cross.status_code == 200, cross.text
    assert cross.json()["count"] == 0


def test_failed_latest_run_keeps_the_last_successful_results_and_badge(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    bench = _direct_workbench(db)
    root = _center(db, bench, code="KROOT", budget="1000.00")
    _add_direct_result(
        db,
        bench,
        employee_no="E0001",
        centers=[root],
        gross="100.00",
    )
    failed = PayrollCalcRun(
        payroll_month_id=bench.month.id,
        trigger=PayrollCalcRunTrigger.MANUAL,
        status=PayrollCalcRunStatus.FAILED,
        config_snapshot_version=1,
        config_snapshot={},
        input_version=0,
        input_snapshot={},
        started_at=bench.run.finished_at,
        finished_at=bench.run.finished_at,
        error_code="calc_run_failed",
        error_message="核算失败",
    )
    db.add(failed)
    db.commit()

    response = _stats(client, superuser_token_headers, bench.company.id)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["data_source"] == "current"
    assert body["latest_run_failed"] is True
    assert body["data"][0]["gross"] == "100.00"


def test_invalid_calendar_month_is_a_422(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    company = create_company(db)
    response = _stats(
        client,
        superuser_token_headers,
        company.id,
        month="0000-01",
    )
    assert response.status_code == 422
    drill = _drill(
        client,
        superuser_token_headers,
        company.id,
        month="0000-01",
    )
    assert drill.status_code == 422


def test_unknown_company_wins_over_a_filter_conflict(
    client: TestClient, superuser_token_headers: dict[str, str]
) -> None:
    response = _drill(
        client,
        superuser_token_headers,
        uuid.uuid4(),
        cost_org_id=str(uuid.uuid4()),
        unassigned="true",
    )
    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "not_found"
