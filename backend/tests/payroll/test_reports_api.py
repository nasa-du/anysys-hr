"""Department summary report contract (spec 10.4 and 12.3.13).

Seam: ``/api/v1/payroll/reports/department-summary``. The tests drive the real
calculation and payment path so the summary reads the same attribution
snapshots as the payroll list. The tree is built from frozen root-to-leaf
department paths, parents roll up descendants inclusively, and the company row
is the whole-company total. Paid months read the latest paid snapshot; months
without a successful run return an empty table plus month status. The Excel
export writes an explanation sheet and an audit row without amounts.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from io import BytesIO
from typing import Any
from urllib.parse import unquote

import pytest
from fastapi.testclient import TestClient
from openpyxl import load_workbook
from sqlmodel import Session, col, select

from app.core.config import settings
from app.enums import PayrollExportStatus, PayrollExportType, PayrollMonthStatus
from app.models import (
    Company,
    Department,
    Employee,
    PayrollExport,
    PayrollMonth,
    PayrollResultValue,
    SalaryFieldDef,
)
from tests.payroll.calc_fixtures import (
    add_monthly_inputs,
    create_config_bundle,
    create_scope_employee,
    lock_attendance,
)
from tests.utils.factories import create_company, create_department

MONTH = "2026-09"
MONTH_DATE = date(2026, 9, 1)
API = f"{settings.API_V1_STR}/payroll"

AMOUNT_KEYS = ("gross", "social_this", "tax", "paid_advance", "net")


def _url(path: str) -> str:
    return f"{API}{path}"


def _detail(response: Any) -> dict[str, Any]:
    return response.json()["detail"]


def _report(
    client: TestClient,
    headers: dict[str, str],
    company_id: uuid.UUID,
    month: str = MONTH,
) -> Any:
    return client.get(
        _url("/reports/department-summary/"),
        headers=headers,
        params={"company_id": str(company_id), "month": month},
    )


def _report_export(
    client: TestClient,
    headers: dict[str, str],
    company_id: uuid.UUID,
    month: str = MONTH,
) -> Any:
    return client.get(
        _url("/reports/department-summary/export.xlsx"),
        headers=headers,
        params={"company_id": str(company_id), "month": month},
    )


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


def _results(
    client: TestClient,
    headers: dict[str, str],
    company_id: uuid.UUID,
    *,
    dept_id: uuid.UUID,
) -> dict[str, Any]:
    response = client.get(
        _url("/results/"),
        headers=headers,
        params={
            "company_id": str(company_id),
            "month": MONTH,
            "dept_id": str(dept_id),
            "limit": 200,
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


def _expected_department(
    client: TestClient,
    headers: dict[str, str],
    company_id: uuid.UUID,
    dept_id: uuid.UUID,
) -> tuple[int, dict[str, Decimal]]:
    body = _results(client, headers, company_id, dept_id=dept_id)
    totals = {key: Decimal("0") for key in AMOUNT_KEYS}
    for row in body["data"]:
        for key in AMOUNT_KEYS:
            totals[key] += Decimal(row["values"][key])
    return body["count"], totals


def _assert_department_matches_results(
    client: TestClient,
    headers: dict[str, str],
    company_id: uuid.UUID,
    row: dict[str, Any],
) -> None:
    count, totals = _expected_department(
        client, headers, company_id, uuid.UUID(row["dept_id"])
    )
    assert row["headcount"] == count
    for key in AMOUNT_KEYS:
        assert Decimal(row[key]) == totals[key], (row["dept_name"], key)


def _audit_rows(db: Session, company_id: uuid.UUID) -> list[PayrollExport]:
    db.expire_all()
    return list(
        db.exec(
            select(PayrollExport)
            .where(
                col(PayrollExport.company_id) == company_id,
                col(PayrollExport.export_type)
                == PayrollExportType.DEPARTMENT_SUMMARY_XLSX,
            )
            .order_by(col(PayrollExport.created_at).asc())
        ).all()
    )


@dataclass(frozen=True)
class ReportFixture:
    company_id: uuid.UUID
    root: Department
    child: Department
    grandchild: Department
    employees: list[Employee]


@pytest.fixture
def workbench(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> Iterator[ReportFixture]:
    """Four employees across three frozen department levels."""
    bundle = create_config_bundle(db)
    child = create_department(
        db,
        company=bundle.company,
        parent=bundle.department,
        dept_code="DCHILD",
        dept_name="一车间",
    )
    grandchild = create_department(
        db,
        company=bundle.company,
        parent=child,
        dept_code="DGRAND",
        dept_name="一组",
    )
    employees = [
        create_scope_employee(
            db,
            bundle,
            employee_no="E0001",
            employee_name="张三",
            dept=grandchild,
            hire_date=date(2025, 1, 1),
        ),
        create_scope_employee(
            db,
            bundle,
            employee_no="E0002",
            employee_name="李四",
            dept=child,
            hire_date=date(2025, 1, 1),
        ),
        create_scope_employee(
            db,
            bundle,
            employee_no="E0003",
            employee_name="王五",
            dept=bundle.department,
            hire_date=date(2025, 1, 1),
        ),
        create_scope_employee(
            db,
            bundle,
            employee_no="E0004",
            employee_name="赵六",
            dept=bundle.department,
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
    yield ReportFixture(
        company_id=bundle.company.id,
        root=bundle.department,
        child=child,
        grandchild=grandchild,
        employees=employees,
    )


def test_all_report_endpoints_require_login(
    client: TestClient, workbench: ReportFixture
) -> None:
    assert _report(client, {}, workbench.company_id).status_code == 401
    assert _report_export(client, {}, workbench.company_id).status_code == 401


def test_current_month_builds_an_inclusive_frozen_path_tree(
    client: TestClient,
    superuser_token_headers: dict[str, str],
    workbench: ReportFixture,
) -> None:
    response = _report(client, superuser_token_headers, workbench.company_id)
    assert response.status_code == 200, response.text
    body = response.json()

    assert body["company_id"] == str(workbench.company_id)
    assert body["month"] == MONTH
    assert body["status"] == "calculated"
    assert body["data_source"] == "current"
    assert body["snapshot_version"] is None
    assert body["calc_run_id"] is not None
    assert body["needs_recalc"] is False
    assert body["generated_at"]

    rows = body["data"]
    assert [row["dept_name"] for row in rows] == ["生产部", "一车间", "一组"]
    assert [row["level"] for row in rows] == [1, 2, 3]
    assert [row["headcount"] for row in rows] == [4, 2, 1]
    for row in rows:
        _assert_department_matches_results(
            client, superuser_token_headers, workbench.company_id, row
        )

    assert body["totals"]["headcount"] == 4
    company_count, company_totals = _expected_department(
        client, superuser_token_headers, workbench.company_id, workbench.root.id
    )
    assert company_count == 4
    for key in AMOUNT_KEYS:
        assert Decimal(body["totals"][key]) == company_totals[key]
    # gross + social + tax + advances = net
    assert (
        Decimal(body["totals"]["gross"])
        + Decimal(body["totals"]["social_this"])
        + Decimal(body["totals"]["tax"])
        + Decimal(body["totals"]["paid_advance"])
        == Decimal(body["totals"]["net"])
    )


def test_paid_month_reads_the_latest_snapshot_and_freezes_paths(
    client: TestClient,
    superuser_token_headers: dict[str, str],
    workbench: ReportFixture,
    db: Session,
) -> None:
    current = _report(
        client, superuser_token_headers, workbench.company_id
    ).json()
    assert _action(
        client,
        superuser_token_headers,
        "confirm",
        company_id=workbench.company_id,
    ).status_code == 200
    paid = _action(
        client,
        superuser_token_headers,
        "pay",
        company_id=workbench.company_id,
    )
    assert paid.status_code == 200, paid.text

    # Current result rows may be rewritten after payment; official reads must not.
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

    company = db.get(Company, workbench.company_id)
    assert company is not None
    company.company_name = "改名后的公司"
    db.add(company)
    db.commit()

    response = _report(client, superuser_token_headers, workbench.company_id)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "paid"
    assert body["data_source"] == "snapshot"
    assert body["snapshot_version"] == 1
    assert body["calc_run_id"] is None
    # The snapshot's company-name snapshot is self-contained and does not
    # change when the company is renamed later.
    assert body["company_name"] == "荣新建设"
    assert [row["dept_name"] for row in body["data"]] == [
        "生产部",
        "一车间",
        "一组",
    ]
    assert [row["headcount"] for row in body["data"]] == [4, 2, 1]
    assert body["data"] == current["data"]
    assert body["totals"] == current["totals"]

    exported = _report_export(client, superuser_token_headers, workbench.company_id)
    assert exported.status_code == 200, exported.text
    (audit,) = _audit_rows(db, workbench.company_id)
    assert audit.snapshot_id is not None
    assert audit.snapshot_version == 1
    assert audit.calc_run_id is None


def test_draft_with_old_results_summarizes_them_and_marks_needs_recalc(
    client: TestClient,
    superuser_token_headers: dict[str, str],
    workbench: ReportFixture,
    db: Session,
) -> None:
    db.expire_all()
    month_row = db.exec(
        select(PayrollMonth).where(
            col(PayrollMonth.company_id) == workbench.company_id
        )
    ).one()
    month_row.status = PayrollMonthStatus.DRAFT
    db.add(month_row)
    db.commit()

    response = _report(client, superuser_token_headers, workbench.company_id)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "draft"
    assert body["data_source"] == "current"
    assert body["needs_recalc"] is True
    assert [row["headcount"] for row in body["data"]] == [4, 2, 1]


def test_no_successful_run_returns_an_empty_table_plus_status(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    company = create_company(db)
    response = _report(client, superuser_token_headers, company.id)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["month"] == MONTH
    assert body["status"] == "draft"
    assert body["data_source"] == "none"
    assert body["snapshot_version"] is None
    assert body["calc_run_id"] is None
    assert body["data"] == []
    assert body["totals"]["headcount"] == 0
    for key in AMOUNT_KEYS:
        assert Decimal(body["totals"][key]) == Decimal("0.00")


def test_unknown_company_returns_404(
    client: TestClient, superuser_token_headers: dict[str, str]
) -> None:
    response = _report(client, superuser_token_headers, uuid.uuid4())
    assert response.status_code == 404
    assert _detail(response)["code"] == "not_found"


def test_export_writes_a_tree_workbook_with_an_explanation_and_audit_row(
    client: TestClient,
    superuser_token_headers: dict[str, str],
    workbench: ReportFixture,
    db: Session,
) -> None:
    response = _report_export(client, superuser_token_headers, workbench.company_id)
    assert response.status_code == 200, response.text
    assert response.content[:2] == b"PK"
    assert (
        response.headers["content-type"]
        == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    assert response.headers["cache-control"] == "no-store"
    disposition = response.headers["content-disposition"]
    assert 'filename="department-summary-2026-09.xlsx"' in disposition
    assert "filename*=UTF-8''" in disposition
    assert unquote(disposition).endswith("部门汇总-2026-09.xlsx")

    workbook = load_workbook(BytesIO(response.content))
    assert workbook.sheetnames == ["部门汇总", "说明"]
    detail = workbook["部门汇总"]
    values = [[cell.value for cell in row] for row in detail.iter_rows()]
    assert values[0] == [
        "部门",
        "人数",
        "应发工资",
        "本期社保",
        "本期个税",
        "预支工资",
        "实发工资",
    ]
    data_rows = values[1:-1]
    assert [row[1] for row in data_rows] == [4, 2, 1]
    assert data_rows[1][0] == "    DCHILD 一车间"
    assert data_rows[2][0] == "        DGRAND 一组"
    assert values[-1][0] == "公司合计"
    assert values[-1][1] == 4
    assert all(isinstance(row[2], (int, float)) for row in data_rows)
    assert detail.cell(row=2, column=2).number_format in ("General", "0")
    assert detail.cell(row=2, column=3).number_format == "#,##0.00"

    note = {
        row[0].value: row[1].value
        for row in workbook["说明"].iter_rows()
        if len(row) >= 2
    }
    assert note["公司"] == "荣新建设"
    assert note["月份"] == MONTH
    assert note["状态"] == "已核算"
    assert "当前成功核算批次" in note["数据源"]
    assert note["模板版本"] == "department-summary-v1"
    assert note["生成时间"]

    (audit,) = _audit_rows(db, workbench.company_id)
    assert audit.status is PayrollExportStatus.SUCCEEDED
    assert audit.format == "xlsx"
    assert audit.mode is None
    assert audit.snapshot_id is None
    assert audit.snapshot_version is None
    assert audit.calc_run_id is not None
    assert audit.month_status_at_creation == "calculated"
    assert audit.employee_count == 4
    assert audit.filter == {"scope": "company"}
    assert audit.filter_hash is not None and len(audit.filter_hash) == 64
    assert audit.operator_name
    assert audit.template_version == "department-summary-v1"
    # The audit is an export record, never a copy of amounts.
    assert not hasattr(audit, "gross")


def test_export_without_a_successful_run_is_an_empty_workbook_plus_status(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    company = create_company(db)
    response = _report_export(client, superuser_token_headers, company.id)
    assert response.status_code == 200, response.text
    workbook = load_workbook(BytesIO(response.content))
    detail = workbook["部门汇总"]
    values = [[cell.value for cell in row] for row in detail.iter_rows()]
    assert len(values) == 2
    assert values[0][0] == "部门"
    assert values[1][0] == "公司合计"
    assert values[1][1] == 0

    note = {
        row[0].value: row[1].value
        for row in workbook["说明"].iter_rows()
        if len(row) >= 2
    }
    assert note["状态"] == "草稿"
    assert note["数据源"] == "无成功核算结果"

    (audit,) = _audit_rows(db, company.id)
    assert audit.status is PayrollExportStatus.SUCCEEDED
    assert audit.employee_count == 0
