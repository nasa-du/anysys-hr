"""Payslip PDF contract (spec 10.1, 10.2, and 12.3.12).

Seam: ``/api/v1/payroll/payslips/{employee_id}``. The tests drive the real
calculation path so preview reads a successful run and official reads the paid
snapshot. They cover source selection, freezing, the fixed four-cell summary,
category grouping, one-page A4 rendering, error codes, and the no-amount audit
row.
"""

from __future__ import annotations

import re
import uuid
import zlib
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any
from urllib.parse import unquote

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, col, select

from app.core.config import settings
from app.enums import (
    PayrollExportStatus,
    PayrollExportType,
    SalaryFieldCategory,
)
from app.models import Employee, PayrollExport, PayrollResult, PayrollResultValue, User
from app.services.payroll import payslips as payslip_service
from app.services.payroll.calc import context as calc_context
from tests.payroll.calc_fixtures import (
    add_monthly_inputs,
    create_config_bundle,
    create_scope_employee,
    lock_attendance,
)

MONTH = "2026-09"
MONTH_DATE = date(2026, 9, 1)
API = f"{settings.API_V1_STR}/payroll"


def _url(path: str) -> str:
    return f"{API}{path}"


def _pdf_font_names(pdf: bytes) -> set[str]:
    """Read embedded font names from the PDF's compressed object streams."""
    names: set[str] = set()
    for match in re.finditer(rb"stream\r?\n(.*?)\r?\nendstream", pdf, re.S):
        try:
            payload = zlib.decompress(match.group(1))
        except zlib.error:
            continue
        names.update(
            name.decode("latin-1")
            for name in re.findall(rb"/FontName /([^\s/]+)", payload)
        )
    return names


def _detail(response: Any) -> dict[str, Any]:
    return response.json()["detail"]


def _payslip(
    client: TestClient,
    headers: dict[str, str],
    company_id: uuid.UUID,
    employee_id: uuid.UUID,
    **params: Any,
) -> Any:
    return client.get(
        _url(f"/payslips/{employee_id}"),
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


def _create_custom_field(
    client: TestClient,
    headers: dict[str, str],
    *,
    field_key: str,
    label: str,
    visible: bool,
    display_order: int,
) -> dict[str, Any]:
    response = client.post(
        _url("/field-defs/"),
        headers=headers,
        json={
            "field_key": field_key,
            "label": label,
            "category": SalaryFieldCategory.REFERENCE.value,
            "calc_mode": "fixed",
            "fixed_value": "300.00",
            "visible": visible,
            "display_order": display_order,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def _update_field(
    client: TestClient,
    headers: dict[str, str],
    field: dict[str, Any],
    **changes: Any,
) -> dict[str, Any]:
    response = client.patch(
        _url(f"/field-defs/{field['id']}"),
        headers=headers,
        json={**changes, "base_revision_no": field["revision_no"]},
    )
    assert response.status_code == 200, response.text
    return response.json()


def _superuser(db: Session) -> User:
    return db.exec(
        select(User).where(col(User.email) == settings.FIRST_SUPERUSER)
    ).one()


@dataclass(frozen=True)
class PayslipFixture:
    company_id: uuid.UUID
    employee: Employee
    other_employee: Employee
    visible_field: dict[str, Any]
    hidden_field: dict[str, Any]


@pytest.fixture
def workbench(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> Iterator[PayslipFixture]:
    """Two in-scope employees with a successful calculation and custom fields."""
    bundle = create_config_bundle(db)
    employee = create_scope_employee(
        db,
        bundle,
        employee_no="E0001",
        employee_name="张三",
        hire_date=date(2025, 1, 1),
    )
    other = create_scope_employee(
        db,
        bundle,
        employee_no="E0002",
        employee_name="李四",
        hire_date=date(2025, 1, 1),
    )
    visible_field = _create_custom_field(
        client,
        superuser_token_headers,
        field_key="meal_fixed",
        label="餐补固定",
        visible=True,
        display_order=1000,
    )
    hidden_field = _create_custom_field(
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
        employees=[employee, other],
    )
    lock_attendance(
        db, company=bundle.company, month=MONTH_DATE, employees=[employee, other]
    )
    response = _calculate(client, superuser_token_headers, bundle.company.id)
    assert response.status_code == 200, response.text
    yield PayslipFixture(
        company_id=bundle.company.id,
        employee=employee,
        other_employee=other,
        visible_field=visible_field,
        hidden_field=hidden_field,
    )


def _successful_run_id(db: Session, company_id: uuid.UUID) -> uuid.UUID:
    from app.models import PayrollMonth

    db.expire_all()
    month_row = db.exec(
        select(PayrollMonth).where(col(PayrollMonth.company_id) == company_id)
    ).one()
    run = calc_context.last_successful_run(db, month_row.id)
    assert run is not None
    return run.id


def _audit_rows(db: Session, company_id: uuid.UUID) -> list[PayrollExport]:
    db.expire_all()
    return list(
        db.exec(
            select(PayrollExport)
            .where(
                col(PayrollExport.company_id) == company_id,
                col(PayrollExport.export_type) == PayrollExportType.PAYSLIP_SINGLE,
            )
            .order_by(
                col(PayrollExport.created_at).asc(),
                col(PayrollExport.id).asc(),
            )
        ).all()
    )


def test_all_payslip_endpoints_require_login(
    client: TestClient, workbench: PayslipFixture
) -> None:
    response = _payslip(client, {}, workbench.company_id, workbench.employee.id)
    assert response.status_code == 401


def test_mode_defaults_to_preview_without_a_snapshot_and_official_with_one(
    client: TestClient,
    superuser_token_headers: dict[str, str],
    workbench: PayslipFixture,
    db: Session,
) -> None:
    preview = _payslip(
        client,
        superuser_token_headers,
        workbench.company_id,
        workbench.employee.id,
    )
    assert preview.status_code == 200, preview.text
    assert _audit_rows(db, workbench.company_id)[0].mode == "preview"

    _action(client, superuser_token_headers, "confirm", company_id=workbench.company_id)
    _action(client, superuser_token_headers, "pay", company_id=workbench.company_id)
    official = _payslip(
        client,
        superuser_token_headers,
        workbench.company_id,
        workbench.employee.id,
    )
    assert official.status_code == 200, official.text
    assert _audit_rows(db, workbench.company_id)[-1].mode == "official"


def test_preview_returns_a_pdf_with_disposition_and_no_store(
    client: TestClient,
    superuser_token_headers: dict[str, str],
    workbench: PayslipFixture,
    db: Session,
) -> None:
    response = _payslip(
        client,
        superuser_token_headers,
        workbench.company_id,
        workbench.employee.id,
        mode="preview",
    )
    assert response.status_code == 200, response.text
    assert response.content.startswith(b"%PDF-")
    assert response.headers["content-type"] == "application/pdf"
    assert response.headers["cache-control"] == "no-store"
    disposition = response.headers["content-disposition"]
    assert 'filename="payslip-2026-09-E0001.pdf"' in disposition
    assert "filename*=UTF-8''" in disposition
    assert unquote(disposition).endswith("工资条-2026-09-E0001-张三.pdf")

    (audit,) = _audit_rows(db, workbench.company_id)
    assert audit.status is PayrollExportStatus.SUCCEEDED
    assert audit.format == "pdf"
    assert audit.mode == "preview"
    assert audit.snapshot_id is None
    assert audit.snapshot_version is None
    assert audit.calc_run_id is not None
    assert audit.month_status_at_creation == "calculated"
    assert audit.employee_count == 1
    assert audit.filter == {"employee_id": str(workbench.employee.id)}
    assert audit.filter_hash is not None and len(audit.filter_hash) == 64
    assert audit.operator_name
    assert audit.template_version == "payslip-v1"
    assert audit.progress_done == 1
    assert audit.progress_total == 1


def test_preview_groups_by_global_category_and_uses_the_fixed_summary(
    client: TestClient,
    superuser_token_headers: dict[str, str],
    workbench: PayslipFixture,
    db: Session,
) -> None:
    db.expire_all()
    document = payslip_service.generate_payslip(
        db,
        company_id=workbench.company_id,
        month=MONTH_DATE,
        employee_id=workbench.employee.id,
        mode="preview",
        actor=_superuser(db),
    )
    html = document.html

    assert document.page_count == 1
    assert document.content.startswith(b"%PDF-")
    fonts = _pdf_font_names(document.content)
    assert any("PayrollSans" in name for name in fonts)
    assert not any("YaHei" in name or "SimSun" in name for name in fonts)
    assert "工资条" in html
    assert "2026-09" in html
    assert "张三" in html
    assert "E0001" in html
    assert workbench.employee.position_id is not None
    assert "未发放 · 预览" in html
    assert "已核算" in html
    assert "待重算" not in html
    assert "最近核算失败" not in html

    for group_label in ("计薪项", "加减项", "代扣项", "参考项"):
        assert group_label in html
    for subtotal_label in ("计薪项小计", "加减项小计", "代扣项小计"):
        assert subtotal_label in html

    assert "餐补固定" in html
    assert "隐藏餐补" not in html

    # paid_advance stays inside the deduction group, before the reference group.
    deduction = html.index("代扣项")
    reference = html.index("参考项")
    assert "已发" in html[deduction:reference]

    # The fixed four-cell summary, regardless of global totals.
    for label in ("应发工资", "本期社保", "本期个税", "实发工资"):
        assert label in html
    assert "计薪项小计" in html[html.index("计薪项") : html.index("加减项")]

    detail = client.get(
        _url(f"/results/{workbench.employee.id}"),
        headers=superuser_token_headers,
        params={"company_id": str(workbench.company_id), "month": MONTH},
    ).json()
    values = {field["field_key"]: field["value"] for field in detail["fields"]}
    gross = f"{Decimal(values['gross']):,.2f}"
    net = f"{Decimal(values['net']):,.2f}"
    social = f"{Decimal(values['social_this']):,.2f}"
    tax = f"{Decimal(values['tax']):,.2f}"
    assert gross in html
    assert net in html
    assert social in html
    assert tax in html
    # The four summary cells carry the actual social and tax deduction values,
    # not just the total-category gross/net pair.
    summary = html[html.index('data-testid="payslip-summary"') :]
    assert f">{gross}<" in summary
    assert f">{social}<" in summary
    assert f">{tax}<" in summary
    assert f">{net}<" in summary

    # Custom fields follow the global order at the end of the reference group.
    assert html.index("餐补固定") > html.index("节假日加班(小时)")

    (audit,) = _audit_rows(db, workbench.company_id)
    assert audit.status is PayrollExportStatus.SUCCEEDED


def test_render_failure_returns_artifact_write_failed_and_audits(
    client: TestClient,
    superuser_token_headers: dict[str, str],
    workbench: PayslipFixture,
    db: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def explode(_html: str) -> tuple[bytes, int]:
        raise RuntimeError("renderer unavailable")

    monkeypatch.setattr(payslip_service, "render_payslip_pdf", explode)
    response = _payslip(
        client,
        superuser_token_headers,
        workbench.company_id,
        workbench.employee.id,
        mode="preview",
    )
    assert response.status_code == 409
    assert _detail(response)["code"] == "artifact_write_failed"

    (audit,) = _audit_rows(db, workbench.company_id)
    assert audit.status is PayrollExportStatus.FAILED
    assert audit.error_code == "artifact_write_failed"
    assert audit.employee_count == 0


def test_preview_rejects_a_month_without_a_successful_run(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    bundle = create_config_bundle(db)
    employee = create_scope_employee(
        db,
        bundle,
        employee_no="E0001",
        employee_name="张三",
        hire_date=date(2025, 1, 1),
    )
    response = _payslip(
        client, superuser_token_headers, bundle.company.id, employee.id, mode="preview"
    )
    assert response.status_code == 409
    assert _detail(response)["code"] == "no_successful_run"

    (audit,) = _audit_rows(db, bundle.company.id)
    assert audit.status is PayrollExportStatus.FAILED
    assert audit.error_code == "no_successful_run"
    assert audit.mode == "preview"
    assert audit.employee_count == 0


def test_official_rejects_a_month_without_a_paid_snapshot(
    client: TestClient,
    superuser_token_headers: dict[str, str],
    workbench: PayslipFixture,
    db: Session,
) -> None:
    response = _payslip(
        client,
        superuser_token_headers,
        workbench.company_id,
        workbench.employee.id,
        mode="official",
    )
    assert response.status_code == 409
    assert _detail(response)["code"] == "no_paid_snapshot"

    (audit,) = _audit_rows(db, workbench.company_id)
    assert audit.status is PayrollExportStatus.FAILED
    assert audit.error_code == "no_paid_snapshot"
    assert audit.mode == "official"
    assert audit.snapshot_id is None
    assert audit.month_status_at_creation == "calculated"


def test_preview_rejects_a_paid_month(
    client: TestClient,
    superuser_token_headers: dict[str, str],
    workbench: PayslipFixture,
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
    response = _payslip(
        client,
        superuser_token_headers,
        workbench.company_id,
        workbench.employee.id,
        mode="preview",
    )
    assert response.status_code == 409
    assert _detail(response)["code"] == "month_not_previewable"

    (audit,) = _audit_rows(db, workbench.company_id)
    assert audit.status is PayrollExportStatus.FAILED
    assert audit.error_code == "month_not_previewable"
    assert audit.mode == "preview"
    assert audit.month_status_at_creation == "paid"


def test_official_payslip_freezes_the_paid_snapshot(
    client: TestClient,
    superuser_token_headers: dict[str, str],
    workbench: PayslipFixture,
    db: Session,
) -> None:
    assert (
        _action(
            client, superuser_token_headers, "confirm", company_id=workbench.company_id
        ).status_code
        == 200
    )
    paid = _action(
        client, superuser_token_headers, "pay", company_id=workbench.company_id
    )
    assert paid.status_code == 200, paid.text
    paid_at = paid.json()["paid_at"]

    updated = _update_field(
        client,
        superuser_token_headers,
        workbench.visible_field,
        label="餐补新版",
        visible=False,
    )
    assert updated["label"] == "餐补新版"
    _create_custom_field(
        client,
        superuser_token_headers,
        field_key="late_field",
        label="后加字段",
        visible=True,
        display_order=1020,
    )

    # The current result rows may change after payment; official must not read them.
    meal_field_id = uuid.UUID(workbench.visible_field["id"])
    db.expire_all()
    for value in db.exec(
        select(PayrollResultValue).where(
            col(PayrollResultValue.field_def_id) == meal_field_id
        )
    ).all():
        value.value = Decimal("777.00")
        db.add(value)
    db.commit()

    db.expire_all()
    document = payslip_service.generate_payslip(
        db,
        company_id=workbench.company_id,
        month=MONTH_DATE,
        employee_id=workbench.employee.id,
        mode="official",
        actor=_superuser(db),
    )
    html = document.html
    assert document.page_count == 1
    assert "已发放" in html
    assert "发放日期" in html
    assert paid_at[:10] in html
    assert "餐补固定" in html
    assert "餐补新版" not in html
    assert "后加字段" not in html
    assert "777.00" not in html
    assert "300" in html
    summary = html[html.index('data-testid="payslip-summary"') :]
    assert ">-800.00<" in summary
    assert ">-300.00<" in summary

    (audit,) = _audit_rows(db, workbench.company_id)
    assert audit.status is PayrollExportStatus.SUCCEEDED
    assert audit.mode == "official"
    assert audit.snapshot_id is not None
    assert audit.snapshot_version == 1
    assert audit.calc_run_id is None
    assert audit.month_status_at_creation == "paid"


def test_official_after_unlock_still_reads_the_latest_snapshot(
    client: TestClient,
    superuser_token_headers: dict[str, str],
    workbench: PayslipFixture,
    db: Session,
) -> None:
    _action(client, superuser_token_headers, "confirm", company_id=workbench.company_id)
    _action(client, superuser_token_headers, "pay", company_id=workbench.company_id)
    unlocked = _action(
        client,
        superuser_token_headers,
        "unlock",
        company_id=workbench.company_id,
        body={"reason": "补发调整"},
    )
    assert unlocked.status_code == 200, unlocked.text
    assert unlocked.json()["status"] == "confirmed"

    official = _payslip(
        client,
        superuser_token_headers,
        workbench.company_id,
        workbench.employee.id,
        mode="official",
    )
    assert official.status_code == 200, official.text
    preview = _payslip(
        client,
        superuser_token_headers,
        workbench.company_id,
        workbench.employee.id,
        mode="preview",
    )
    assert preview.status_code == 200, preview.text

    audits = {audit.mode: audit for audit in _audit_rows(db, workbench.company_id)}
    assert set(audits) == {"official", "preview"}
    assert audits["official"].snapshot_version == 1
    assert audits["preview"].snapshot_id is None


def test_employee_from_another_company_returns_404(
    client: TestClient,
    superuser_token_headers: dict[str, str],
    workbench: PayslipFixture,
    db: Session,
) -> None:
    other = create_config_bundle(db)
    employee = create_scope_employee(
        db,
        other,
        employee_no="E9001",
        employee_name="外人",
        hire_date=date(2025, 1, 1),
    )
    response = _payslip(
        client,
        superuser_token_headers,
        workbench.company_id,
        employee.id,
        mode="preview",
    )
    assert response.status_code == 404
    assert _detail(response)["code"] == "not_found"

    (audit,) = _audit_rows(db, workbench.company_id)
    assert audit.status is PayrollExportStatus.FAILED
    assert audit.error_code == "not_found"


def test_employee_out_of_scope_returns_409(
    client: TestClient,
    superuser_token_headers: dict[str, str],
    workbench: PayslipFixture,
    db: Session,
) -> None:
    # A hire date inside the month but after the calculation run: the employee
    # is scoped yet has no result and no snapshot entry.
    from app.models import Company, Department, PayrollMonth, Position
    from tests.utils.factories import create_employee

    company = db.get(Company, workbench.company_id)
    assert company is not None
    month_row = db.exec(
        select(PayrollMonth).where(col(PayrollMonth.company_id) == workbench.company_id)
    ).one()
    source = db.get(Employee, workbench.employee.id)
    assert source is not None
    department = db.get(Department, source.dept_id)
    position = db.get(Position, source.position_id)
    assert department is not None and position is not None
    employee = create_employee(
        db,
        dept=department,
        position=position,
        employee_no="E0003",
        name="王五",
        hire_date=date(2026, 9, 1),
    )
    assert employee.id not in {
        row.employee_id
        for row in db.exec(
            select(PayrollResult).where(
                col(PayrollResult.payroll_month_id) == month_row.id
            )
        ).all()
    }
    response = _payslip(
        client,
        superuser_token_headers,
        workbench.company_id,
        employee.id,
        mode="preview",
    )
    assert response.status_code == 409
    assert _detail(response)["code"] == "employee_not_in_scope"


def test_preview_rejects_a_calc_run_that_is_no_longer_current(
    client: TestClient,
    superuser_token_headers: dict[str, str],
    workbench: PayslipFixture,
    db: Session,
) -> None:
    old_run_id = _successful_run_id(db, workbench.company_id)
    recalculated = _calculate(client, superuser_token_headers, workbench.company_id)
    assert recalculated.status_code == 200, recalculated.text

    response = _payslip(
        client,
        superuser_token_headers,
        workbench.company_id,
        workbench.employee.id,
        mode="preview",
        calc_run_id=str(old_run_id),
    )
    assert response.status_code == 409
    assert _detail(response)["code"] == "source_changed"

    (audit,) = _audit_rows(db, workbench.company_id)
    assert audit.status is PayrollExportStatus.FAILED
    assert audit.error_code == "source_changed"

    fresh = _payslip(
        client,
        superuser_token_headers,
        workbench.company_id,
        workbench.employee.id,
        mode="preview",
        calc_run_id=str(_successful_run_id(db, workbench.company_id)),
    )
    assert fresh.status_code == 200, fresh.text
