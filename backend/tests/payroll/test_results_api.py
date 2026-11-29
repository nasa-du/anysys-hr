"""Payroll result list, detail, and detail-export HTTP contract.

Seam: ``/api/v1/payroll/results`` (spec 9 and 12.3.11). The tests exercise the
real calculation path so attribution, attendance source, producer runs, and
snapshot freezing are the same rows the payroll list reads. Filters, totals,
sorting, pagination, no-run responses, the xlsx export, and its audit row are
covered here.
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
from app.enums import PayrollExportStatus, PayrollExportType, PayrollResultSource
from app.models import (
    CostCenter,
    Department,
    Employee,
    PayrollExport,
    PayrollResult,
    PayrollResultValue,
    SalaryFieldDef,
)
from app.services.payroll import results as results_service
from tests.payroll.calc_fixtures import (
    ATTENDANCE_VALUES,
    add_monthly_inputs,
    create_config_bundle,
    create_scope_employee,
    lock_attendance,
)
from tests.utils.factories import create_cost_center, create_department
from tests.utils.payroll_factories import create_payroll_month

MONTH = "2026-09"
MONTH_DATE = date(2026, 9, 1)
API = f"{settings.API_V1_STR}/payroll"


def _url(path: str) -> str:
    return f"{API}{path}"


def _detail(response: Any) -> dict[str, Any]:
    return response.json()["detail"]


def _list(
    client: TestClient,
    headers: dict[str, str],
    company_id: uuid.UUID,
    **params: Any,
) -> Any:
    return client.get(
        _url("/results/"),
        headers=headers,
        params={"company_id": str(company_id), "month": MONTH, **params},
    )


def _calculate(
    client: TestClient,
    headers: dict[str, str],
    company_id: uuid.UUID,
) -> Any:
    return client.post(
        _url(f"/months/{MONTH}/calculate"),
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
) -> Any:
    return client.post(
        _url(f"/months/{MONTH}/{action}"),
        headers=headers,
        params={"company_id": str(company_id)},
        json=body,
    )


def _detail_url(
    client: TestClient,
    headers: dict[str, str],
    company_id: uuid.UUID,
    employee_id: uuid.UUID,
) -> Any:
    return client.get(
        _url(f"/results/{employee_id}"),
        headers=headers,
        params={"company_id": str(company_id), "month": MONTH},
    )


def _export(
    client: TestClient,
    headers: dict[str, str],
    company_id: uuid.UUID,
    **params: Any,
) -> Any:
    return client.get(
        _url("/results/export.xlsx"),
        headers=headers,
        params={"company_id": str(company_id), "month": MONTH, **params},
    )


@dataclass(frozen=True)
class ResultFixture:
    company_id: uuid.UUID
    department: Department
    child_department: Department
    cost_center: CostCenter
    child_cost_center: CostCenter
    employees: list[Employee]
    visible_field_id: uuid.UUID


def _create_custom_field(
    client: TestClient,
    headers: dict[str, str],
    *,
    field_key: str,
    label: str,
    category: str = "reference",
    calc_mode: str = "fixed",
    fixed_value: str | None = "300.00",
    visible: bool = True,
    display_order: int = 1000,
) -> dict[str, Any]:
    response = client.post(
        _url("/field-defs/"),
        headers=headers,
        json={
            "field_key": field_key,
            "label": label,
            "category": category,
            "calc_mode": calc_mode,
            "fixed_value": fixed_value,
            "visible": visible,
            "display_order": display_order,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


@pytest.fixture
def workbench(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> Iterator[ResultFixture]:
    """Four in-scope employees across a department and cost-center hierarchy."""
    bundle = create_config_bundle(db)
    child_department = create_department(
        db, company=bundle.company, parent=bundle.department, dept_name="一车间"
    )
    cost_center = create_cost_center(
        db, company=bundle.company, cost_org_name="生产成本中心"
    )
    child_cost_center = create_cost_center(
        db, company=bundle.company, parent=cost_center, cost_org_name="一车间成本"
    )
    employees = [
        create_scope_employee(
            db,
            bundle,
            employee_no="E0001",
            employee_name="张三",
            dept=child_department,
            cost_org=child_cost_center,
            hire_date=date(2025, 1, 1),
        ),
        create_scope_employee(
            db,
            bundle,
            employee_no="E0002",
            employee_name="李四",
            dept=child_department,
            cost_org=cost_center,
            hire_date=date(2025, 1, 1),
        ),
        create_scope_employee(
            db,
            bundle,
            employee_no="E0003",
            employee_name="王五",
            dept=bundle.department,
            cost_org=cost_center,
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
    field = _create_custom_field(
        client,
        superuser_token_headers,
        field_key="meal_fixed",
        label="餐补固定",
        display_order=1000,
    )
    _create_custom_field(
        client,
        superuser_token_headers,
        field_key="meal_hidden",
        label="隐藏餐补",
        visible=False,
        display_order=1010,
    )
    add_monthly_inputs(
        db,
        company_id=bundle.company.id,
        month=MONTH_DATE,
        employees=employees,
    )
    lock_attendance(db, company=bundle.company, month=MONTH_DATE, employees=employees)
    response = _calculate(client, superuser_token_headers, bundle.company.id)
    assert response.status_code == 200, response.text
    yield ResultFixture(
        company_id=bundle.company.id,
        department=bundle.department,
        child_department=child_department,
        cost_center=cost_center,
        child_cost_center=child_cost_center,
        employees=employees,
        visible_field_id=uuid.UUID(field["id"]),
    )


def test_all_result_endpoints_require_login(
    client: TestClient, workbench: ResultFixture
) -> None:
    employee_id = workbench.employees[0].id
    assert _list(client, {}, workbench.company_id).status_code == 401
    assert _detail_url(client, {}, workbench.company_id, employee_id).status_code == 401
    assert _export(client, {}, workbench.company_id).status_code == 401


def test_list_returns_dynamic_fields_values_and_whole_set_totals(
    client: TestClient,
    superuser_token_headers: dict[str, str],
    workbench: ResultFixture,
) -> None:
    response = _list(client, superuser_token_headers, workbench.company_id)
    assert response.status_code == 200, response.text
    body = response.json()

    assert body["count"] == 4
    assert body["data_source"] == "current"
    assert body["snapshot_version"] is None
    assert body["month"]["status"] == "calculated"
    assert body["totals"]["employee_count"] == 4
    assert len(body["data"]) == 4

    fields = body["fields"]
    keys = [field["field_key"] for field in fields]
    assert keys == sorted(
        keys,
        key=lambda key: next(
            (item["display_order"], item["field_key"])
            for item in fields
            if item["field_key"] == key
        ),
    )
    assert "meal_fixed" in keys
    visible_keys = [field["field_key"] for field in fields if field["visible"]]
    assert set(body["totals"]["values"]) == set(visible_keys)
    by_key = {field["field_key"]: field for field in fields}
    assert by_key["gross"]["format"] == "money"
    assert by_key["gross"]["category"] == "total"
    assert by_key["weekday_full"]["format"] == "days"
    assert by_key["ot_weekday_hours"]["format"] == "hours"
    meal = by_key["meal_fixed"]
    assert meal["format"] == "number"
    assert meal["calc_mode"] == "fixed"
    assert meal["source_key"] is None
    hidden = by_key["meal_hidden"]
    assert hidden["visible"] is False
    assert "meal_hidden" not in body["totals"]["values"]

    row = next(
        item for item in body["data"] if item["employee"]["employee_no"] == "E0001"
    )
    assert row["employee"]["employee_name"] == "张三"
    assert row["attribution"]["dept_name"] == "一车间"
    assert row["attribution"]["cost_org_name"] == "一车间成本"
    assert [node["name"] for node in row["attribution"]["dept_path"]] == [
        workbench.department.dept_name,
        "一车间",
    ]
    assert set(row["values"]) == set(keys)
    assert Decimal(row["values"]["meal_fixed"]) == Decimal("300")
    assert Decimal(row["values"]["meal_hidden"]) == Decimal("300")
    assert row["values"]["weekday_full"] == "21.0"
    assert row["values"]["ot_weekday_hours"] == "10.00"

    paged = _list(
        client, superuser_token_headers, workbench.company_id, limit=1, skip=0
    ).json()
    assert paged["count"] == 4
    assert len(paged["data"]) == 1
    assert paged["totals"] == body["totals"]
    assert (
        _list(
            client, superuser_token_headers, workbench.company_id, limit=201
        ).status_code
        == 422
    )
    assert (
        _list(
            client, superuser_token_headers, workbench.company_id, limit=200
        ).status_code
        == 200
    )


def test_list_filters_department_descendants_position_cost_center_and_keyword(
    client: TestClient,
    superuser_token_headers: dict[str, str],
    workbench: ResultFixture,
) -> None:
    def employee_nos(**params: Any) -> list[str]:
        response = _list(
            client, superuser_token_headers, workbench.company_id, **params
        )
        assert response.status_code == 200, response.text
        return [row["employee"]["employee_no"] for row in response.json()["data"]]

    assert employee_nos(dept_id=str(workbench.department.id)) == [
        "E0001",
        "E0002",
        "E0003",
        "E0004",
    ]
    assert employee_nos(dept_id=str(workbench.child_department.id)) == [
        "E0001",
        "E0002",
    ]
    assert employee_nos(
        cost_org_id=str(workbench.cost_center.id), include_descendants="true"
    ) == ["E0001", "E0002", "E0003"]
    assert employee_nos(
        cost_org_id=str(workbench.cost_center.id), include_descendants="false"
    ) == ["E0002", "E0003"]
    assert employee_nos(unassigned="true") == ["E0004"]
    assert employee_nos(keyword="李四") == ["E0002"]
    assert employee_nos(keyword="e0003") == ["E0003"]
    assert employee_nos(keyword="不存在") == []
    assert (
        employee_nos(dept_id=str(workbench.child_department.id), unassigned="true")
        == []
    )
    both = _list(
        client,
        superuser_token_headers,
        workbench.company_id,
        cost_org_id=str(workbench.cost_center.id),
        unassigned="true",
    )
    assert both.status_code == 409
    assert _detail(both)["code"] == "invalid_reference"


def test_list_sort_pagination_and_invalid_sort(
    client: TestClient,
    superuser_token_headers: dict[str, str],
    workbench: ResultFixture,
) -> None:
    def ordered(**params: Any) -> list[str]:
        response = _list(
            client, superuser_token_headers, workbench.company_id, **params
        )
        assert response.status_code == 200, response.text
        return [row["employee"]["employee_no"] for row in response.json()["data"]]

    assert ordered() == ["E0001", "E0002", "E0003", "E0004"]
    assert ordered(sort="-employee_no") == ["E0004", "E0003", "E0002", "E0001"]
    child_first = workbench.child_department.dept_code > workbench.department.dept_code
    assert ordered(sort="-dept_code") == (
        ["E0001", "E0002", "E0003", "E0004"]
        if child_first
        else ["E0003", "E0004", "E0001", "E0002"]
    )
    # Every employee has the same gross, so the employee-number tiebreaker
    # decides ascending order even for a descending field sort.
    assert ordered(sort="-gross") == ["E0001", "E0002", "E0003", "E0004"]
    assert ordered(limit=2, skip=2) == ["E0003", "E0004"]

    invalid = _list(
        client, superuser_token_headers, workbench.company_id, sort="not_a_field"
    )
    assert invalid.status_code == 409
    assert _detail(invalid)["code"] == "invalid_reference"


def test_detail_explains_fields_sources_formulas_dependencies_and_consistency(
    client: TestClient,
    superuser_token_headers: dict[str, str],
    workbench: ResultFixture,
) -> None:
    employee = workbench.employees[0]
    response = _detail_url(
        client, superuser_token_headers, workbench.company_id, employee.id
    )
    assert response.status_code == 200, response.text
    body = response.json()

    assert body["month"] == MONTH
    assert body["month_status"] == "calculated"
    assert body["data_source"] == "current"
    assert body["snapshot_version"] is None
    assert body["employee"]["employee_no"] == "E0001"
    assert body["run"]["status"] == "succeeded"
    assert body["run"]["trigger"] == "initial"
    assert body["attendance_source"]["values"] == ATTENDANCE_VALUES
    assert body["attendance_source"]["attendance_snapshot_version"] == 3
    assert body["attendance_source"]["attendance_month_id"]
    assert body["attendance_source"]["attendance_snapshot_id"]

    fields = {field["field_key"]: field for field in body["fields"]}
    assert fields["base_pay"]["calc_mode"] == "formula"
    assert "base_salary" in fields["base_pay"]["formula"]
    dependency_keys = {item["key"] for item in fields["base_pay"]["dependencies"]}
    assert "base_salary" in dependency_keys
    assert "weekday_full" in dependency_keys
    dependency = next(
        item
        for item in fields["base_pay"]["dependencies"]
        if item["key"] == "base_salary"
    )
    assert dependency["kind"] == "composition"
    assert Decimal(dependency["value"]) == Decimal("10000")

    parameter_keys = {item["key"] for item in fields["paid_leave_pay"]["parameters"]}
    assert "avg_pay_days" in parameter_keys
    assert Decimal(fields["paid_leave_pay"]["value"]) > 0
    overtime_keys = {item["key"] for item in fields["ot_subsidy"]["parameters"]}
    assert {"avg_pay_days", "work_hours", "ot_mult_weekday"} <= overtime_keys

    hightemp = fields["hightemp"]
    assert hightemp["source"] == PayrollResultSource.PLAN.value
    assert hightemp["composition"]["version_no"] == 1
    assert hightemp["composition"]["source_column"] == "hightemp_subsidy"
    assert hightemp["composition"]["comp_code"]
    assert Decimal(hightemp["composition"]["amount"]) == Decimal("300")

    meal = fields["meal_fixed"]
    assert meal["source"] == PayrollResultSource.FIXED.value
    assert meal["formula"] is None
    assert Decimal(meal["fixed_value"]) == Decimal("300")
    assert Decimal(meal["value"]) == Decimal("300")

    assert {check["check"] for check in body["consistency"]} == {
        "normal_pay",
        "addon_sum",
        "gross",
        "deduct_sum",
        "net",
    }
    assert all(check["status"] == "pass" for check in body["consistency"])
    assert all(check["expected"] == check["actual"] for check in body["consistency"])
    assert body["warnings"] == []


def test_detail_not_found_and_no_successful_run(
    client: TestClient,
    superuser_token_headers: dict[str, str],
    workbench: ResultFixture,
    db: Session,
) -> None:
    missing = _detail_url(
        client, superuser_token_headers, workbench.company_id, uuid.uuid4()
    )
    assert missing.status_code == 404
    assert _detail(missing)["code"] == "not_found"

    fresh = create_config_bundle(db)
    employee = create_scope_employee(
        db, fresh, employee_no="E9001", hire_date=date(2025, 1, 1)
    )
    cross_company = _detail_url(
        client, superuser_token_headers, workbench.company_id, employee.id
    )
    assert cross_company.status_code == 404
    assert _detail(cross_company)["code"] == "not_found"

    no_run = _detail_url(client, superuser_token_headers, fresh.company.id, employee.id)
    assert no_run.status_code == 409
    assert _detail(no_run)["code"] == "no_successful_run"


def test_no_run_list_is_empty_with_month_reasons(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    fresh = create_config_bundle(db)
    create_payroll_month(db, company=fresh.company, month=MONTH_DATE, status="draft")
    response = _list(client, superuser_token_headers, fresh.company.id)
    assert response.status_code == 200, response.text
    body = response.json()

    assert body["data"] == []
    assert body["count"] == 0
    assert body["data_source"] == "none"
    assert body["snapshot_version"] is None
    assert body["totals"]["employee_count"] == 0
    assert set(body["totals"]["values"]) == {
        field["field_key"] for field in body["fields"] if field["visible"]
    }
    assert body["month"]["exists"] is True
    assert body["month"]["status"] == "draft"
    reason_codes = {reason["code"] for reason in body["reasons"]}
    assert "no_successful_run" in reason_codes

    missing_month = _list(
        client,
        superuser_token_headers,
        fresh.company.id,
        month="2026-12",
    )
    assert missing_month.status_code == 200
    assert "no_month" in {reason["code"] for reason in missing_month.json()["reasons"]}

    failed = _calculate(client, superuser_token_headers, fresh.company.id)
    assert failed.status_code == 409
    after_failure = _list(client, superuser_token_headers, fresh.company.id).json()
    reason_codes = {reason["code"] for reason in after_failure["reasons"]}
    assert "no_successful_run" in reason_codes
    # Without a prior successful result the message must not claim one.
    assert "latest_run_failed" not in reason_codes


def test_detail_and_list_use_frozen_paid_snapshot_until_unlock(
    client: TestClient,
    superuser_token_headers: dict[str, str],
    workbench: ResultFixture,
    db: Session,
) -> None:
    employee = workbench.employees[0]
    assert (
        _action(
            client, superuser_token_headers, "confirm", company_id=workbench.company_id
        ).status_code
        == 200
    )
    assert (
        _action(
            client, superuser_token_headers, "pay", company_id=workbench.company_id
        ).status_code
        == 200
    )

    # A display change after payment must not rewrite the issued snapshot.
    current = client.get(
        _url(f"/field-defs/{workbench.visible_field_id}"),
        headers=superuser_token_headers,
    ).json()
    patched = client.patch(
        _url(f"/field-defs/{workbench.visible_field_id}"),
        headers=superuser_token_headers,
        json={
            "label": "餐补固定(新)",
            "visible": False,
            "base_revision_no": current["revision_no"],
        },
    )
    assert patched.status_code == 200, patched.text

    result = db.exec(
        select(PayrollResult).where(col(PayrollResult.employee_id) == employee.id)
    ).one()
    field_def = db.exec(
        select(SalaryFieldDef).where(SalaryFieldDef.field_key == "meal_fixed")
    ).one()
    value = db.exec(
        select(PayrollResultValue).where(
            col(PayrollResultValue.result_id) == result.id,
            col(PayrollResultValue.field_def_id) == field_def.id,
        )
    ).one()
    value.value = Decimal("999.00")
    db.add(value)
    db.commit()

    paid_list = _list(client, superuser_token_headers, workbench.company_id).json()
    assert paid_list["month"]["status"] == "paid"
    assert paid_list["data_source"] == "snapshot"
    assert paid_list["snapshot_version"] == 1
    paid_field = next(
        field for field in paid_list["fields"] if field["field_key"] == "meal_fixed"
    )
    assert paid_field["label"] == "餐补固定"
    assert paid_field["visible"] is True
    paid_row = next(
        row for row in paid_list["data"] if row["employee"]["employee_no"] == "E0001"
    )
    assert Decimal(paid_row["values"]["meal_fixed"]) == Decimal("300")

    paid_detail = _detail_url(
        client, superuser_token_headers, workbench.company_id, employee.id
    ).json()
    assert paid_detail["data_source"] == "snapshot"
    assert paid_detail["snapshot_version"] == 1
    paid_detail_fields = {field["field_key"]: field for field in paid_detail["fields"]}
    assert paid_detail_fields["meal_fixed"]["label"] == "餐补固定"
    assert Decimal(paid_detail_fields["meal_fixed"]["value"]) == Decimal("300")

    unlocked = _action(
        client,
        superuser_token_headers,
        "unlock",
        company_id=workbench.company_id,
        body={"reason": "补发调整"},
    )
    assert unlocked.status_code == 200, unlocked.text

    current_list = _list(client, superuser_token_headers, workbench.company_id).json()
    assert current_list["month"]["status"] == "confirmed"
    assert current_list["month"]["has_paid_snapshot"] is True
    assert current_list["data_source"] == "current"
    current_field = next(
        field for field in current_list["fields"] if field["field_key"] == "meal_fixed"
    )
    assert current_field["label"] == "餐补固定(新)"
    assert current_field["visible"] is False
    current_row = next(
        row for row in current_list["data"] if row["employee"]["employee_no"] == "E0001"
    )
    assert Decimal(current_row["values"]["meal_fixed"]) == Decimal("999")


def test_export_matches_filters_and_sort_and_writes_audit(
    client: TestClient,
    superuser_token_headers: dict[str, str],
    workbench: ResultFixture,
    db: Session,
) -> None:
    response = _export(
        client,
        superuser_token_headers,
        workbench.company_id,
        dept_id=str(workbench.child_department.id),
        sort="-employee_no",
    )
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    disposition = response.headers["content-disposition"]
    assert disposition.startswith("attachment;")
    assert "filename*=UTF-8''" in disposition
    encoded = disposition.split("filename*=UTF-8''", 1)[1]
    assert unquote(encoded) == "工资明细-2026-09.xlsx"

    workbook = load_workbook(BytesIO(response.content))
    assert workbook.sheetnames == ["工资明细", "说明"]
    sheet = workbook["工资明细"]
    headers = [cell.value for cell in sheet[1]]
    assert headers[:4] == ["工号", "姓名", "部门", "岗位"]
    assert "餐补固定" in headers
    assert "隐藏餐补" not in headers
    assert headers[-1] == "餐补固定"
    assert "实发工资" in headers
    assert sheet.freeze_panes == "A2"
    assert sheet.auto_filter.ref
    numbers = [cell.value for cell in sheet[2]]
    assert numbers[0] == "E0002"
    assert numbers[1] == "李四"
    assert [cell.value for cell in sheet[3]][0] == "E0001"
    assert len(list(sheet.iter_rows(min_row=2))) == 2
    meal_col = headers.index("餐补固定") + 1
    assert Decimal(str(sheet[2][meal_col - 1].value)) == Decimal("300")
    assert sheet[2][meal_col - 1].number_format == "0.####"
    money_col = headers.index("应发工资") + 1
    assert sheet[2][money_col - 1].number_format == "#,##0.00"
    days_col = headers.index("工作日满勤") + 1
    assert sheet[2][days_col - 1].number_format == "0.0"
    hours_col = headers.index("工作日加班(小时)") + 1
    assert sheet[2][hours_col - 1].number_format == "0.00"

    note = {row[0]: row[1] for row in workbook["说明"].iter_rows(values_only=True)}
    assert note["月份"] == MONTH
    assert note["数据源"].startswith("当前成功核算批次")
    assert note["模板版本"] == "payroll-detail-v1"

    db.expire_all()
    audit = db.exec(
        select(PayrollExport).where(
            col(PayrollExport.company_id) == workbench.company_id,
            col(PayrollExport.export_type) == PayrollExportType.PAYROLL_DETAIL_XLSX,
        )
    ).one()
    assert audit.status is PayrollExportStatus.SUCCEEDED
    assert audit.format == "xlsx"
    assert audit.employee_count == 2
    assert audit.filter is not None
    assert audit.filter["dept_id"] == str(workbench.child_department.id)
    assert audit.filter["sort"] == "-employee_no"
    assert audit.calc_run_id is not None
    assert audit.snapshot_id is None
    assert audit.template_version == "payroll-detail-v1"
    assert audit.operator_name


def test_export_without_successful_run_returns_409_and_audits_failure(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    fresh = create_config_bundle(db)
    response = _export(client, superuser_token_headers, fresh.company.id)
    assert response.status_code == 409
    assert _detail(response)["code"] == "no_successful_run"

    db.expire_all()
    audit = db.exec(
        select(PayrollExport).where(
            col(PayrollExport.company_id) == fresh.company.id,
            col(PayrollExport.export_type) == PayrollExportType.PAYROLL_DETAIL_XLSX,
        )
    ).one()
    assert audit.status is PayrollExportStatus.FAILED
    assert audit.error_code == "no_successful_run"
    assert audit.employee_count == 0


def test_export_row_limit_is_enforced(
    client: TestClient,
    superuser_token_headers: dict[str, str],
    workbench: ResultFixture,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(results_service, "MAX_EXPORT_ROWS", 1)
    response = _export(client, superuser_token_headers, workbench.company_id)
    assert response.status_code == 409
    assert _detail(response)["code"] == "batch_too_large"


def test_export_paid_month_reads_the_frozen_snapshot(
    client: TestClient,
    superuser_token_headers: dict[str, str],
    workbench: ResultFixture,
    db: Session,
) -> None:
    assert (
        _action(
            client, superuser_token_headers, "confirm", company_id=workbench.company_id
        ).status_code
        == 200
    )
    assert (
        _action(
            client, superuser_token_headers, "pay", company_id=workbench.company_id
        ).status_code
        == 200
    )
    field_def = db.exec(
        select(SalaryFieldDef).where(SalaryFieldDef.field_key == "meal_fixed")
    ).one()
    for result in db.exec(
        select(PayrollResult).where(
            col(PayrollResult.company_id) == workbench.company_id
        )
    ).all():
        value = db.exec(
            select(PayrollResultValue).where(
                col(PayrollResultValue.result_id) == result.id,
                col(PayrollResultValue.field_def_id) == field_def.id,
            )
        ).one()
        value.value = Decimal("777.00")
        db.add(value)
    db.commit()

    response = _export(client, superuser_token_headers, workbench.company_id)
    assert response.status_code == 200, response.text
    sheet = load_workbook(BytesIO(response.content))["工资明细"]
    headers = [cell.value for cell in sheet[1]]
    meal_col = headers.index("餐补固定")
    assert Decimal(str(sheet[2][meal_col].value)) == Decimal("300")

    db.expire_all()
    audit = db.exec(
        select(PayrollExport).where(
            col(PayrollExport.company_id) == workbench.company_id,
            col(PayrollExport.export_type) == PayrollExportType.PAYROLL_DETAIL_XLSX,
        )
    ).one()
    assert audit.snapshot_id is not None
    assert audit.snapshot_version == 1
    assert audit.calc_run_id is None
    assert audit.month_status_at_creation == "paid"


def test_list_response_has_no_store_cache_header(
    client: TestClient,
    superuser_token_headers: dict[str, str],
    workbench: ResultFixture,
) -> None:
    response = _list(client, superuser_token_headers, workbench.company_id)
    assert response.headers["cache-control"] == "no-store"
    detail = _detail_url(
        client, superuser_token_headers, workbench.company_id, workbench.employees[0].id
    )
    assert detail.headers["cache-control"] == "no-store"


def test_filters_and_rows_use_frozen_attribution_after_a_transfer(
    client: TestClient,
    superuser_token_headers: dict[str, str],
    workbench: ResultFixture,
    db: Session,
) -> None:
    transferred = workbench.employees[3]
    stored = db.get(Employee, transferred.id)
    assert stored is not None
    stored.dept_id = workbench.child_department.id
    stored.cost_org_id = workbench.child_cost_center.id
    db.add(stored)
    db.commit()

    response = _list(
        client,
        superuser_token_headers,
        workbench.company_id,
        dept_id=str(workbench.department.id),
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert "E0004" in {row["employee"]["employee_no"] for row in body["data"]}
    row = next(
        item for item in body["data"] if item["employee"]["employee_no"] == "E0004"
    )
    assert row["attribution"]["dept_name"] == workbench.department.dept_name
    assert row["attribution"]["cost_org_id"] is None

    child = _list(
        client,
        superuser_token_headers,
        workbench.company_id,
        dept_id=str(workbench.child_department.id),
    ).json()
    assert "E0004" not in {item["employee"]["employee_no"] for item in child["data"]}

    new_cost = _list(
        client,
        superuser_token_headers,
        workbench.company_id,
        cost_org_id=str(workbench.child_cost_center.id),
    ).json()
    assert "E0004" not in {item["employee"]["employee_no"] for item in new_cost["data"]}


def test_detail_includes_negative_net_warning_from_the_producing_run(
    client: TestClient,
    superuser_token_headers: dict[str, str],
    workbench: ResultFixture,
) -> None:
    employee = workbench.employees[0]
    update = client.put(
        _url(f"/months/{MONTH}/inputs/{employee.id}"),
        headers=superuser_token_headers,
        params={"company_id": str(workbench.company_id)},
        json={"values": [{"field_key": "paid_advance", "value": "-999999.00"}]},
    )
    assert update.status_code == 200, update.text
    recalculated = _calculate(client, superuser_token_headers, workbench.company_id)
    assert recalculated.status_code == 200, recalculated.text

    detail = _detail_url(
        client, superuser_token_headers, workbench.company_id, employee.id
    ).json()
    warnings = {warning["code"]: warning for warning in detail["warnings"]}
    assert "negative_net" in warnings
    assert warnings["negative_net"]["message"]
    assert detail["run"]["trigger"] == "manual"


def test_detail_ignores_fields_created_after_the_producing_run(
    client: TestClient,
    superuser_token_headers: dict[str, str],
    workbench: ResultFixture,
) -> None:
    _create_custom_field(
        client,
        superuser_token_headers,
        field_key="late_fixed",
        label="后建固定",
        display_order=1100,
    )
    detail = _detail_url(
        client,
        superuser_token_headers,
        workbench.company_id,
        workbench.employees[0].id,
    ).json()
    assert "late_fixed" not in {field["field_key"] for field in detail["fields"]}

    listed = _list(client, superuser_token_headers, workbench.company_id).json()
    assert "late_fixed" in {field["field_key"] for field in listed["fields"]}
