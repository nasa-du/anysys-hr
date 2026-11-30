"""Payroll monthly import and manual input HTTP contract.

Seam: ``/api/v1/payroll/imports`` and
``/api/v1/payroll/months/{month}/inputs`` (spec 7 and 12.3.8-12.3.9). The
tests cover the file contract, preview/commit/discard lifecycle, overwrite
semantics, ``input_version``, scope revalidation, and manual-entry blocking.
"""

import uuid
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from io import BytesIO
from typing import Any

import pytest
from fastapi.testclient import TestClient
from openpyxl import Workbook
from sqlmodel import Session, col, select

from app.core.config import settings
from app.core.errors import DomainError
from app.enums import (
    AttendanceMonthStatus,
    EmployeeStatus,
    PayrollImportBatchStatus,
    PayrollInputSource,
    PayrollMonthStatus,
)
from app.models import (
    AttendanceMonth,
    PayrollImportBatch,
    PayrollImportBatchRow,
    PayrollImportMappingTemplate,
    PayrollInputValue,
    PayrollMonth,
    PayrollMonthInput,
    SalaryFieldDef,
)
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
from tests.utils.payroll_factories import create_payroll_month
from tests.utils.user import create_random_user

MONTH = "2026-09"
MONTH_DATE = date(2026, 9, 1)
IMPORTS_URL = f"{settings.API_V1_STR}/payroll/imports"
INPUTS_URL = f"{settings.API_V1_STR}/payroll/months/{MONTH}/inputs"

HEADER = "工号,姓名,话费,车补,其他,生产奖,提成,行政扣减,本期社保,本期个税,已发"


def error_detail(response: Any) -> dict[str, Any]:
    return response.json()["detail"]


class Fixture:
    """A company with in-scope, resigned, future, and other-company employees."""

    def __init__(self, db: Session) -> None:
        self.company = create_company(db)
        self.other_company = create_company(db)
        self.department = create_department(db, company=self.company)
        self.position = create_position(db, company=self.company)
        self.other_department = create_department(db, company=self.other_company)
        self.other_position = create_position(db, company=self.other_company)
        self.employee = create_employee(
            db,
            dept=self.department,
            position=self.position,
            employee_no="E001",
            name="张三",
            hire_date=date(2025, 1, 1),
        )
        self.second = create_employee(
            db,
            dept=self.department,
            position=self.position,
            employee_no="E002",
            name="李四",
            hire_date=date(2025, 1, 1),
        )
        self.resigned = create_employee(
            db,
            dept=self.department,
            position=self.position,
            employee_no="E003",
            name="王五",
            hire_date=date(2025, 1, 1),
            status=EmployeeStatus.RESIGNED,
            resign_date=date(2026, 8, 31),
        )
        self.future = create_employee(
            db,
            dept=self.department,
            position=self.position,
            employee_no="E004",
            name="赵六",
            hire_date=date(2026, 10, 1),
        )
        self.other_employee = create_employee(
            db,
            dept=self.other_department,
            position=self.other_position,
            employee_no="E900",
            name="外司员工",
            hire_date=date(2025, 1, 1),
        )
        self.operator = create_random_user(db)


def preview_text(
    client: TestClient,
    headers: dict[str, str],
    fixture: Fixture,
    text: str,
    *,
    month: str = MONTH,
    column_mapping: dict[str, Any] | None = None,
) -> Any:
    data: dict[str, Any] = {
        "company_id": str(fixture.company.id),
        "month": month,
        "text": text,
    }
    if column_mapping is not None:
        import json

        data["column_mapping"] = json.dumps(column_mapping)
    return client.post(f"{IMPORTS_URL}/preview", headers=headers, data=data)


def commit(client: TestClient, headers: dict[str, str], batch_id: str) -> Any:
    return client.post(f"{IMPORTS_URL}/{batch_id}/commit", headers=headers)


def put_input(
    client: TestClient,
    headers: dict[str, str],
    company_id: uuid.UUID,
    employee_id: uuid.UUID,
    values: list[dict[str, Any]],
) -> Any:
    return client.put(
        f"{INPUTS_URL}/{employee_id}",
        headers=headers,
        params={"company_id": str(company_id)},
        json={"values": values},
    )


def month_row(db: Session, company_id: uuid.UUID) -> PayrollMonth | None:
    db.expire_all()
    return db.exec(
        select(PayrollMonth).where(
            col(PayrollMonth.company_id) == company_id,
            col(PayrollMonth.month) == MONTH_DATE,
        )
    ).first()


def input_value(
    db: Session, company_id: uuid.UUID, employee_id: uuid.UUID, field_key: str
) -> PayrollInputValue | None:
    row = month_row(db, company_id)
    if row is None:
        return None
    db.expire_all()
    return db.exec(
        select(PayrollInputValue)
        .join(
            PayrollMonthInput,
            col(PayrollInputValue.input_id) == col(PayrollMonthInput.id),
        )
        .join(
            SalaryFieldDef,
            col(PayrollInputValue.field_def_id) == col(SalaryFieldDef.id),
        )
        .where(
            col(PayrollMonthInput.payroll_month_id) == row.id,
            col(PayrollMonthInput.employee_id) == employee_id,
            col(SalaryFieldDef.field_key) == field_key,
        )
    ).first()


def test_import_and_input_endpoints_require_login(client: TestClient) -> None:
    batch_id = uuid.uuid7()
    employee_id = uuid.uuid7()
    for method, url, kwargs in (
        ("post", f"{IMPORTS_URL}/preview", {"data": {}}),
        ("get", f"{IMPORTS_URL}/mapping-template", {}),
        ("get", f"{IMPORTS_URL}/", {}),
        ("get", f"{IMPORTS_URL}/{batch_id}", {}),
        ("get", f"{IMPORTS_URL}/{batch_id}/rows", {}),
        ("post", f"{IMPORTS_URL}/{batch_id}/commit", {}),
        ("post", f"{IMPORTS_URL}/{batch_id}/discard", {}),
        ("get", INPUTS_URL, {}),
        ("get", f"{INPUTS_URL}/{employee_id}", {}),
        ("put", f"{INPUTS_URL}/{employee_id}", {"json": {"values": []}}),
    ):
        response = getattr(client, method)(url, **kwargs)
        assert response.status_code == 401, (method, url, response.text)
        assert response.json() == {"detail": "未登录或登录状态已过期"}


def test_preview_maps_supported_columns_and_reports_row_outcomes(
    client: TestClient,
    superuser_token_headers: dict[str, str],
    db: Session,
) -> None:
    fixture = Fixture(db)
    csv = "\n".join(
        [
            "工号,姓名,话费,本期社保,工作日出勤,绩效(实),备注",
            "E001,张叁,100,-735,20,1000,x",
            "E002,李四,300,-735,20,1000,x",
            "E002,李四,400,-735,20,1000,x",
            "E003,王五,100,-735,20,1000,x",
            "E004,赵六,100,-735,20,1000,x",
            "E999,未知,100,-735,20,1000,x",
        ]
    )

    response = preview_text(client, superuser_token_headers, fixture, csv)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["stats"] == {
        "source_rows": 6,
        "valid_records": 1,
        "error_records": 5,
        "warning_records": 1,
        "warning_counts": body["stats"]["warning_counts"],
    }
    assert body["stats"]["warning_counts"]["name_mismatch"] == 1
    assert body["stats"]["warning_counts"]["attendance_column_ignored"] == 1
    assert body["stats"]["warning_counts"]["non_importable_column_ignored"] == 1
    assert body["stats"]["warning_counts"]["unknown_column_ignored"] == 1
    assert body["stats"]["warning_counts"]["missing_employee"] == 1
    assert body["can_commit"] is True
    batch = body["batch"]
    assert batch["status"] == "preview"
    assert batch["column_mapping"] == {
        "employee_no": "工号",
        "employee_name": "姓名",
        "performance": "绩效(实)",
        "phone_allowance": "话费",
        "social_this": "本期社保",
        "weekday_attended": "工作日出勤",
    }
    assert batch["header_row_number"] == 1
    assert batch["expires_at"] is not None

    errors = {issue["code"] for issue in body["errors"]}
    assert errors == {
        "duplicate_employee_no",
        "out_of_employment",
        "unknown_employee",
    }
    assert body["error_total"] == 5
    assert body["warnings"][0]["code"] == "attendance_column_ignored"
    assert body["ignored_columns"] == [
        {
            "column": "工作日出勤",
            "kind": "attendance",
            "field_key": "weekday_attended",
            "warning_code": "attendance_column_ignored",
        },
        {
            "column": "绩效(实)",
            "kind": "non_importable",
            "field_key": "performance",
            "warning_code": "non_importable_column_ignored",
        },
        {
            "column": "备注",
            "kind": "unknown",
            "field_key": None,
            "warning_code": "unknown_column_ignored",
        },
    ]
    assert body["ignored_columns"][0]["column"] == "工作日出勤"
    assert body["impact"]["added"]["count"] == 1
    assert body["impact"]["added"]["employees"][0]["employee_no"] == "E001"
    assert body["impact"]["missing"]["count"] == 1
    assert body["impact"]["missing"]["employees"][0]["employee_no"] == "E002"
    assert body["attendance_coverage"]["status"] == "missing"

    samples = body["samples"]
    assert len(samples) == 6
    assert samples[0]["employee_no"] == "E001"
    assert samples[0]["values"] == {
        "phone_allowance": "100.00",
        "social_this": "-735.00",
    }
    assert samples[0]["warnings"][0]["code"] == "name_mismatch"


def test_preview_parses_xlsx_and_reports_sheet_options(
    client: TestClient,
    superuser_token_headers: dict[str, str],
    db: Session,
) -> None:
    fixture = Fixture(db)
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "九月"
    sheet.append(["工号", "话费", "本期社保"])
    sheet.append(["E001", 100, -735])
    buffer = BytesIO()
    workbook.save(buffer)

    response = client.post(
        f"{IMPORTS_URL}/preview",
        headers=superuser_token_headers,
        data={"company_id": str(fixture.company.id), "month": MONTH},
        files={
            "file": (
                "payroll.xlsx",
                buffer.getvalue(),
                "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            )
        },
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["batch"]["source"] == "upload"
    assert body["batch"]["file_name"] == "payroll.xlsx"
    assert body["batch"]["sheet_name"] == "九月"
    assert body["stats"]["valid_records"] == 1
    assert body["samples"][0]["values"]["phone_allowance"] == "100.00"


def test_preview_rejects_fatal_file_contract_problems(
    client: TestClient,
    superuser_token_headers: dict[str, str],
    db: Session,
) -> None:
    fixture = Fixture(db)

    missing_key = preview_text(
        client, superuser_token_headers, fixture, "姓名,话费\n张三,100"
    )
    assert missing_key.status_code == 409
    assert error_detail(missing_key)["code"] == "missing_required_column"

    no_importable = preview_text(
        client,
        superuser_token_headers,
        fixture,
        "工号,工作日出勤\nE001,20",
    )
    assert no_importable.status_code == 409
    assert error_detail(no_importable)["code"] == "no_importable_columns"

    duplicate = preview_text(
        client,
        superuser_token_headers,
        fixture,
        "工号,话费,工号\nE001,100,E001",
    )
    assert duplicate.status_code == 409
    assert error_detail(duplicate)["code"] == "duplicate_column_mapping"

    bad_mapping = preview_text(
        client,
        superuser_token_headers,
        fixture,
        "工号,话费\nE001,100",
        column_mapping={"unknown_field": "话费"},
    )
    assert bad_mapping.status_code == 409
    assert error_detail(bad_mapping)["code"] == "import_parse_failed"

    bad_file_type = client.post(
        f"{IMPORTS_URL}/preview",
        headers=superuser_token_headers,
        data={"company_id": str(fixture.company.id), "month": MONTH},
        files={"file": ("old.xls", b"abc", "application/vnd.ms-excel")},
    )
    assert bad_file_type.status_code == 415
    assert error_detail(bad_file_type)["code"] == "unsupported_file_type"

    # Fatal previews never create a batch.
    assert (
        db.exec(
            select(PayrollImportBatch).where(
                col(PayrollImportBatch.company_id) == fixture.company.id
            )
        ).all()
        == []
    )


def test_preview_applies_explicit_column_mapping(
    client: TestClient,
    superuser_token_headers: dict[str, str],
    db: Session,
) -> None:
    fixture = Fixture(db)
    response = preview_text(
        client,
        superuser_token_headers,
        fixture,
        "工号,金额,话费\nE001,100,5",
        column_mapping={"phone_allowance": "金额"},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["batch"]["column_mapping"]["phone_allowance"] == "金额"
    assert body["samples"][0]["values"] == {"phone_allowance": "100.00"}
    assert {item["column"] for item in body["ignored_columns"]} == {"话费"}


def _locked_attendance(
    db: Session, fixture: Fixture, *, summary_employees: list[Any]
) -> AttendanceMonth:
    month = create_attendance_month(
        db,
        company_id=fixture.company.id,
        month=MONTH_DATE,
        status=AttendanceMonthStatus.LOCKED,
        is_stale=False,
        locked_at=datetime(2026, 10, 5, 2, 0, tzinfo=UTC),
    )
    calc_run = create_calc_run(db, attendance_month_id=month.id)
    create_month_snapshot(
        db,
        attendance_month_id=month.id,
        calc_run_id=calc_run.id,
        locked_by=fixture.operator.id,
        company_id=fixture.company.id,
        month=MONTH_DATE,
        version=3,
        locked_at=datetime(2026, 10, 5, 2, 0, tzinfo=UTC),
    )
    for employee in summary_employees:
        create_attendance_month_summary(
            db,
            company_id=fixture.company.id,
            attendance_month_id=month.id,
            calc_run_id=calc_run.id,
            employee_id=employee.id,
            weekday_full=Decimal("21.0"),
            weekend_full=Decimal("9.0"),
            weekday_attended=Decimal("21.0"),
            weekend_attended=Decimal("0.0"),
            attendance_deduct=Decimal("-125.50"),
        )
    return month


def test_commit_writes_present_columns_and_preserves_absent_columns(
    client: TestClient,
    superuser_token_headers: dict[str, str],
    db: Session,
) -> None:
    fixture = Fixture(db)
    # Manual state: phone and social for both employees.
    for employee in (fixture.employee, fixture.second):
        response = put_input(
            client,
            superuser_token_headers,
            fixture.company.id,
            employee.id,
            [
                {"field_key": "phone_allowance", "value": "50"},
                {"field_key": "social_this", "value": "-100"},
            ],
        )
        assert response.status_code == 200, response.text
    before = month_row(db, fixture.company.id)
    assert before is not None and before.input_version == 2

    preview = preview_text(
        client,
        superuser_token_headers,
        fixture,
        "工号,话费\nE001,100",
    )
    assert preview.status_code == 200, preview.text
    body = preview.json()
    assert body["impact"]["manual_overwrites"]["count"] == 2
    assert "manual_overwrite" in {warning["code"] for warning in body["warnings"]}
    overwrites = {
        (item["employee_no"], item["field_key"], item["old_value"], item["new_value"])
        for item in body["impact"]["manual_overwrites"]["values"]
    }
    assert overwrites == {
        ("E001", "phone_allowance", "50.00", "100.00"),
        ("E002", "phone_allowance", "50.00", "0.00"),
    }

    committed = commit(client, superuser_token_headers, body["batch"]["id"])

    assert committed.status_code == 200, committed.text
    commit_body = committed.json()
    assert commit_body["input_version"] == 3
    assert commit_body["needs_recalc"] is True
    assert commit_body["batch"]["status"] == "committed"
    assert commit_body["batch"]["payroll_month_id"] is not None
    assert commit_body["month"] == MONTH

    row = month_row(db, fixture.company.id)
    assert row is not None
    assert row.status is PayrollMonthStatus.DRAFT
    assert row.input_version == 3

    phone = input_value(db, fixture.company.id, fixture.employee.id, "phone_allowance")
    social = input_value(db, fixture.company.id, fixture.employee.id, "social_this")
    second_phone = input_value(
        db, fixture.company.id, fixture.second.id, "phone_allowance"
    )
    second_social = input_value(
        db, fixture.company.id, fixture.second.id, "social_this"
    )
    assert phone is not None and phone.value == Decimal("100")
    assert phone.source is PayrollInputSource.IMPORT
    assert phone.source_batch_id is not None
    assert social is not None and social.value == Decimal("-100")
    assert social.source is PayrollInputSource.MANUAL
    assert second_phone is not None and second_phone.value == Decimal("0")
    assert second_phone.source is PayrollInputSource.IMPORT
    assert second_social is not None and second_social.value == Decimal("-100")
    assert second_social.source is PayrollInputSource.MANUAL

    # Re-committing the effective batch is a no-op.
    again = commit(client, superuser_token_headers, body["batch"]["id"])
    assert again.status_code == 200, again.text
    assert again.json()["input_version"] == 3
    assert month_row(db, fixture.company.id).input_version == 3

    # A new commit supersedes the old batch and increments once.
    second_preview = preview_text(
        client,
        superuser_token_headers,
        fixture,
        "工号,话费\nE002,200",
    )
    assert second_preview.status_code == 200, second_preview.text
    second_commit = commit(
        client, superuser_token_headers, second_preview.json()["batch"]["id"]
    )
    assert second_commit.status_code == 200, second_commit.text
    assert second_commit.json()["input_version"] == 4
    assert second_commit.json()["superseded_batch_id"] == body["batch"]["id"]
    db.expire_all()
    previous = db.get(PayrollImportBatch, uuid.UUID(body["batch"]["id"]))
    assert previous is not None
    assert previous.status is PayrollImportBatchStatus.SUPERSEDED
    assert previous.superseded_by_batch_id == uuid.UUID(
        second_preview.json()["batch"]["id"]
    )
    assert input_value(
        db, fixture.company.id, fixture.second.id, "phone_allowance"
    ).value == Decimal("200")
    assert input_value(
        db, fixture.company.id, fixture.employee.id, "phone_allowance"
    ).value == Decimal("0")


def test_commit_normalizes_deductions_and_rejects_bad_numbers(
    client: TestClient,
    superuser_token_headers: dict[str, str],
    db: Session,
) -> None:
    fixture = Fixture(db)
    preview = preview_text(
        client,
        superuser_token_headers,
        fixture,
        "\n".join(
            [
                "工号\t话费\t行政扣减\t本期社保",
                "E001\t￥1,234.50\t50\t735",
            ]
        ),
    )

    assert preview.status_code == 200, preview.text
    body = preview.json()
    assert body["stats"]["valid_records"] == 1
    sample = body["samples"][0]
    assert sample["values"] == {
        "phone_allowance": "1234.50",
        "admin_deduct": "50.00",
        "social_this": "-735.00",
    }
    assert {warning["code"] for warning in sample["warnings"]} == {"sign_normalized"}
    assert {warning["field_key"] for warning in sample["warnings"]} == {"social_this"}
    # A blank cell is zero, and the first numeric error stops that row.
    for bad, code in (
        ("0.001", "import_value_scale"),
        ("abc", "invalid_number"),
        ("1000000000000", "invalid_range"),
    ):
        response = preview_text(
            client,
            superuser_token_headers,
            fixture,
            f"工号,话费\nE001,{bad}",
        )
        assert response.status_code == 200, response.text
        errors = response.json()["errors"]
        assert errors[0]["code"] == code
        assert response.json()["stats"]["valid_records"] == 0


def test_commit_revalidates_scope_and_blocks_confirmed_paid_or_expired(
    client: TestClient,
    superuser_token_headers: dict[str, str],
    db: Session,
) -> None:
    fixture = Fixture(db)
    preview = preview_text(
        client, superuser_token_headers, fixture, "工号,话费\nE001,100"
    )
    batch_id = preview.json()["batch"]["id"]

    fixture.employee.hire_date = date(2026, 10, 1)
    db.add(fixture.employee)
    db.commit()
    changed = commit(client, superuser_token_headers, batch_id)
    assert changed.status_code == 409
    assert error_detail(changed)["code"] == "scope_changed"

    fixture.employee.hire_date = date(2025, 1, 1)
    db.add(fixture.employee)
    db.commit()
    expired_batch = db.get(PayrollImportBatch, uuid.UUID(batch_id))
    assert expired_batch is not None
    expired_batch.expires_at = datetime.now(UTC) - timedelta(hours=1)
    db.add(expired_batch)
    db.commit()
    expired = commit(client, superuser_token_headers, batch_id)
    assert expired.status_code == 409
    assert error_detail(expired)["code"] == "preview_expired"

    for status, code in (
        (PayrollMonthStatus.CONFIRMED, "month_confirmed"),
        (PayrollMonthStatus.PAID, "month_paid"),
    ):
        create_payroll_month(
            db, company=fixture.company, month=MONTH_DATE, status=status
        )
        fresh = preview_text(
            client, superuser_token_headers, fixture, "工号,话费\nE001,100"
        )
        assert fresh.status_code == 200, fresh.text
        fresh_body = fresh.json()
        assert fresh_body["can_commit"] is False
        assert fresh_body["commit_blocked_reason"] == code
        blocked = commit(client, superuser_token_headers, fresh_body["batch"]["id"])
        assert blocked.status_code == 409
        assert error_detail(blocked)["code"] == code
        # Remove the month so the next status case can create its own row.
        row = month_row(db, fixture.company.id)
        db.delete(row)
        db.commit()


def test_commit_requires_a_valid_row(
    client: TestClient,
    superuser_token_headers: dict[str, str],
    db: Session,
) -> None:
    fixture = Fixture(db)
    preview = preview_text(
        client, superuser_token_headers, fixture, "工号,话费\nE999,100"
    )
    assert preview.status_code == 200, preview.text
    body = preview.json()
    assert body["stats"]["valid_records"] == 0
    assert body["can_commit"] is False
    assert body["commit_blocked_reason"] == "no_valid_records"

    blocked = commit(client, superuser_token_headers, body["batch"]["id"])
    assert blocked.status_code == 409
    assert error_detail(blocked)["code"] == "no_valid_records"


def test_discard_deletes_rows_and_batch_history_reports_status(
    client: TestClient,
    superuser_token_headers: dict[str, str],
    db: Session,
) -> None:
    fixture = Fixture(db)
    preview = preview_text(
        client, superuser_token_headers, fixture, "工号,话费\nE001,100"
    )
    batch_id = preview.json()["batch"]["id"]

    detail = client.get(f"{IMPORTS_URL}/{batch_id}", headers=superuser_token_headers)
    assert detail.status_code == 200, detail.text
    assert detail.json()["samples"][0]["values"] == {"phone_allowance": "100.00"}

    rows = client.get(f"{IMPORTS_URL}/{batch_id}/rows", headers=superuser_token_headers)
    assert rows.status_code == 200, rows.text
    assert rows.json()["count"] == 1
    assert rows.json()["data"][0]["employee_no"] == "E001"
    assert rows.json()["data"][0]["employee_name"] == "张三"

    history = client.get(
        IMPORTS_URL,
        headers=superuser_token_headers,
        params={"company_id": str(fixture.company.id), "month": MONTH},
    )
    assert history.status_code == 200, history.text
    history_body = history.json()
    assert history_body["count"] == 1
    assert history_body["data"][0]["id"] == batch_id
    assert history_body["data"][0]["can_commit"] is True
    assert history_body["month"] == {
        "month": MONTH,
        "exists": False,
        "status": "draft",
        "input_version": 0,
        "active_batch_id": None,
        "attendance_status": "missing",
        "attendance_month_id": None,
        "attendance_snapshot_version": None,
        "attendance_locked_at": None,
        "attendance_summary_count": 0,
        "attendance_sample": None,
    }

    discarded = client.post(
        f"{IMPORTS_URL}/{batch_id}/discard", headers=superuser_token_headers
    )
    assert discarded.status_code == 200, discarded.text
    assert discarded.json()["status"] == "discarded"
    assert (
        db.exec(
            select(PayrollImportBatchRow).where(
                col(PayrollImportBatchRow.batch_id) == uuid.UUID(batch_id)
            )
        ).all()
        == []
    )
    assert (
        client.post(
            f"{IMPORTS_URL}/{batch_id}/commit", headers=superuser_token_headers
        ).status_code
        == 409
    )
    assert db.get(PayrollImportBatch, uuid.UUID(batch_id)) is not None


def test_batch_rows_support_status_and_severity_filters(
    client: TestClient,
    superuser_token_headers: dict[str, str],
    db: Session,
) -> None:
    fixture = Fixture(db)
    preview = preview_text(
        client,
        superuser_token_headers,
        fixture,
        "工号,姓名,话费\nE001,张叁,100\nE999,未知,100",
    )
    batch_id = preview.json()["batch"]["id"]

    def rows(**params: Any) -> Any:
        response = client.get(
            f"{IMPORTS_URL}/{batch_id}/rows",
            headers=superuser_token_headers,
            params=params,
        )
        assert response.status_code == 200, response.text
        return response.json()

    assert rows()["count"] == 2
    assert rows(severity="error")["count"] == 1
    assert rows(severity="error")["data"][0]["error_code"] == "unknown_employee"
    assert rows(severity="warning")["count"] == 1
    assert rows(severity="warning")["data"][0]["warnings"][0]["code"] == (
        "name_mismatch"
    )
    assert rows(status="valid")["count"] == 1
    page = rows(skip=1, limit=1)
    assert page["count"] == 2
    assert page["data"][0]["source_row_number"] == 3


def test_mapping_template_is_read_after_commit(
    client: TestClient,
    superuser_token_headers: dict[str, str],
    db: Session,
) -> None:
    fixture = Fixture(db)
    missing = client.get(
        f"{IMPORTS_URL}/mapping-template",
        headers=superuser_token_headers,
        params={"company_id": str(fixture.company.id)},
    )
    assert missing.status_code == 404
    assert error_detail(missing)["code"] == "not_found"

    preview = preview_text(
        client, superuser_token_headers, fixture, "工号,话费\nE001,100"
    )
    commit(client, superuser_token_headers, preview.json()["batch"]["id"])

    template = client.get(
        f"{IMPORTS_URL}/mapping-template",
        headers=superuser_token_headers,
        params={"company_id": str(fixture.company.id)},
    )
    assert template.status_code == 200, template.text
    assert template.json()["column_mapping"] == {
        "employee_no": "工号",
        "phone_allowance": "话费",
    }
    assert (
        db.exec(
            select(PayrollImportMappingTemplate).where(
                col(PayrollImportMappingTemplate.company_id) == fixture.company.id
            )
        ).one()
        is not None
    )


def test_preview_reports_attendance_coverage_and_month_context(
    client: TestClient,
    superuser_token_headers: dict[str, str],
    db: Session,
) -> None:
    fixture = Fixture(db)
    _locked_attendance(
        db, fixture, summary_employees=[fixture.employee, fixture.future]
    )

    preview = preview_text(
        client, superuser_token_headers, fixture, "工号,话费\nE001,100"
    )
    assert preview.status_code == 200, preview.text
    coverage = preview.json()["attendance_coverage"]
    assert coverage["status"] == "locked"
    assert coverage["snapshot_version"] == 3
    assert coverage["summary_count"] == 2
    assert coverage["missing"]["count"] == 1
    assert coverage["missing"]["employees"][0]["employee_no"] == "E002"
    assert coverage["extra"]["count"] == 1
    assert coverage["extra"]["employees"][0]["employee_no"] == "E004"
    assert coverage["inconsistent"]["count"] == 0
    assert preview.json()["samples"][0]["attendance_values"] == {
        "weekday_full": "21.0",
        "weekend_full": "9.0",
        "weekday_attended": "21.0",
        "weekend_attended": "0.0",
        "paid_leave_days": "0.0",
        "ot_weekday_hours": "0.00",
        "ot_weekend_hours": "0.00",
        "ot_holiday_hours": "0.00",
        "attendance_deduct": "-125.50",
    }

    history = client.get(
        IMPORTS_URL,
        headers=superuser_token_headers,
        params={"company_id": str(fixture.company.id), "month": MONTH},
    )
    assert history.status_code == 200, history.text
    context = history.json()["month"]
    assert context["attendance_status"] == "locked"
    assert context["attendance_snapshot_version"] == 3
    assert context["attendance_summary_count"] == 2
    assert context["attendance_sample"]["employee_no"] == "E001"
    assert context["attendance_sample"]["values"] == {
        "weekday_full": "21.0",
        "weekend_full": "9.0",
        "weekday_attended": "21.0",
        "weekend_attended": "0.0",
        "paid_leave_days": "0.0",
        "ot_weekday_hours": "0.00",
        "ot_weekend_hours": "0.00",
        "ot_holiday_hours": "0.00",
        "attendance_deduct": "-125.50",
    }


def test_manual_input_list_get_put_validation_and_version(
    client: TestClient,
    superuser_token_headers: dict[str, str],
    db: Session,
) -> None:
    fixture = Fixture(db)

    listing = client.get(
        INPUTS_URL,
        headers=superuser_token_headers,
        params={"company_id": str(fixture.company.id)},
    )
    assert listing.status_code == 200, listing.text
    body = listing.json()
    assert body["count"] == 2
    assert [item["employee_no"] for item in body["data"]] == ["E001", "E002"]
    assert body["input_version"] == 0
    assert [field["field_key"] for field in body["fields"]] == [
        "phone_allowance",
        "car_allowance",
        "other_addon",
        "production_bonus",
        "commission",
        "admin_deduct",
        "social_this",
        "tax",
        "paid_advance",
    ]
    assert body["data"][0]["values"]["phone_allowance"] == "0.00"
    assert body["data"][0]["dept_name"] == fixture.department.dept_name

    keyword = client.get(
        INPUTS_URL,
        headers=superuser_token_headers,
        params={"company_id": str(fixture.company.id), "keyword": "E002"},
    )
    assert [item["employee_no"] for item in keyword.json()["data"]] == ["E002"]
    by_dept = client.get(
        INPUTS_URL,
        headers=superuser_token_headers,
        params={
            "company_id": str(fixture.company.id),
            "dept_id": str(fixture.department.id),
        },
    )
    assert by_dept.json()["count"] == 2

    detail = client.get(
        f"{INPUTS_URL}/{fixture.employee.id}",
        headers=superuser_token_headers,
        params={"company_id": str(fixture.company.id)},
    )
    assert detail.status_code == 200, detail.text
    keys = [field["field_key"] for field in detail.json()["fields"]]
    assert "attendance_deduct" not in keys
    assert "weekday_full" not in keys
    assert len(keys) == 9

    saved = put_input(
        client,
        superuser_token_headers,
        fixture.company.id,
        fixture.employee.id,
        [{"field_key": "phone_allowance", "value": "100.25"}],
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["input_version"] == 1
    phone_field = next(
        field
        for field in saved.json()["fields"]
        if field["field_key"] == "phone_allowance"
    )
    assert phone_field["value"] == "100.25"
    assert phone_field["source"] == "manual"
    assert phone_field["updated_by_name"] is not None
    assert saved.json()["warnings"] == []

    normalized = put_input(
        client,
        superuser_token_headers,
        fixture.company.id,
        fixture.employee.id,
        [{"field_key": "social_this", "value": "735"}],
    )
    assert normalized.status_code == 200, normalized.text
    assert normalized.json()["input_version"] == 2
    social_field = next(
        field
        for field in normalized.json()["fields"]
        if field["field_key"] == "social_this"
    )
    assert social_field["value"] == "-735.00"
    assert normalized.json()["warnings"] == [
        {
            "field_key": "social_this",
            "code": "sign_normalized",
            "message": "「本期社保」已按扣款转为负数",
        }
    ]

    cleared = put_input(
        client,
        superuser_token_headers,
        fixture.company.id,
        fixture.employee.id,
        [{"field_key": "phone_allowance", "value": None}],
    )
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["input_version"] == 3
    cleared_field = next(
        field
        for field in cleared.json()["fields"]
        if field["field_key"] == "phone_allowance"
    )
    assert cleared_field["value"] == "0.00"
    assert cleared_field["source"] == "manual"

    version = month_row(db, fixture.company.id).input_version
    for values, code in (
        ([{"field_key": "phone_allowance", "value": "abc"}], "invalid_number"),
        (
            [{"field_key": "phone_allowance", "value": "1.234"}],
            "import_value_scale",
        ),
        (
            [{"field_key": "phone_allowance", "value": "1000000000000"}],
            "invalid_range",
        ),
        ([{"field_key": "base_pay", "value": "1"}], "field_not_importable"),
        (
            [{"field_key": "attendance_deduct", "value": "1"}],
            "field_not_importable",
        ),
    ):
        failed = put_input(
            client,
            superuser_token_headers,
            fixture.company.id,
            fixture.employee.id,
            values,
        )
        assert failed.status_code == 409, failed.text
        assert error_detail(failed)["code"] == code
        assert values[0]["field_key"] in error_detail(failed)["field_errors"]
    assert month_row(db, fixture.company.id).input_version == version

    out_of_scope = put_input(
        client,
        superuser_token_headers,
        fixture.company.id,
        fixture.future.id,
        [{"field_key": "phone_allowance", "value": "1"}],
    )
    assert out_of_scope.status_code == 409
    assert error_detail(out_of_scope)["code"] == "employee_out_of_scope"

    cross_company = put_input(
        client,
        superuser_token_headers,
        fixture.company.id,
        fixture.other_employee.id,
        [{"field_key": "phone_allowance", "value": "1"}],
    )
    assert cross_company.status_code == 404
    assert error_detail(cross_company)["code"] == "not_found"


def test_manual_input_is_blocked_in_confirmed_and_paid_months(
    client: TestClient,
    superuser_token_headers: dict[str, str],
    db: Session,
) -> None:
    fixture = Fixture(db)
    for status, code in (
        (PayrollMonthStatus.CONFIRMED, "month_confirmed"),
        (PayrollMonthStatus.PAID, "month_paid"),
    ):
        month = create_payroll_month(
            db, company=fixture.company, month=MONTH_DATE, status=status
        )
        response = put_input(
            client,
            superuser_token_headers,
            fixture.company.id,
            fixture.employee.id,
            [{"field_key": "phone_allowance", "value": "1"}],
        )
        assert response.status_code == 409
        assert error_detail(response)["code"] == code
        assert month.input_version == 0
        db.delete(month)
        db.commit()


def test_custom_import_field_is_listed_and_editable(
    client: TestClient,
    superuser_token_headers: dict[str, str],
    db: Session,
) -> None:
    fixture = Fixture(db)
    created = client.post(
        f"{settings.API_V1_STR}/payroll/field-defs/",
        headers=superuser_token_headers,
        json={
            "field_key": "meal_allowance",
            "label": "餐补",
            "category": "addon",
            "calc_mode": "import",
        },
    )
    assert created.status_code == 201, created.text

    listing = client.get(
        INPUTS_URL,
        headers=superuser_token_headers,
        params={"company_id": str(fixture.company.id)},
    )
    assert listing.status_code == 200, listing.text
    assert "meal_allowance" in {
        field["field_key"] for field in listing.json()["fields"]
    }

    saved = put_input(
        client,
        superuser_token_headers,
        fixture.company.id,
        fixture.employee.id,
        [{"field_key": "meal_allowance", "value": "300"}],
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["input_version"] == 1


def test_import_and_manual_input_write_no_attendance_rows(
    client: TestClient,
    superuser_token_headers: dict[str, str],
    db: Session,
) -> None:
    fixture = Fixture(db)
    _locked_attendance(db, fixture, summary_employees=[fixture.employee])
    from sqlalchemy import text

    from tests.utils.attendance_tables import ATTENDANCE_TABLES

    def counts() -> dict[str, int]:
        sql = " UNION ALL ".join(
            f'SELECT {index} AS idx, count(*) AS n FROM "{table}"'
            for index, table in enumerate(ATTENDANCE_TABLES)
        )
        return {ATTENDANCE_TABLES[index]: n for index, n in db.execute(text(sql)).all()}

    before = counts()
    preview = preview_text(
        client, superuser_token_headers, fixture, "工号,话费\nE001,100"
    )
    commit(client, superuser_token_headers, preview.json()["batch"]["id"])
    put_input(
        client,
        superuser_token_headers,
        fixture.company.id,
        fixture.second.id,
        [{"field_key": "phone_allowance", "value": "1"}],
    )
    assert counts() == before


def test_blank_cells_full_width_digits_and_leading_zeros(
    client: TestClient,
    superuser_token_headers: dict[str, str],
    db: Session,
) -> None:
    fixture = Fixture(db)
    zero_padded = create_employee(
        db,
        dept=fixture.department,
        position=fixture.position,
        employee_no="0001",
        name="零号",
        hire_date=date(2025, 1, 1),
    )

    preview = preview_text(
        client,
        superuser_token_headers,
        fixture,
        "\n".join(
            [
                "工号,话费,本期社保",
                "0001,,１２３",
                "E001,100,",
            ]
        ),
    )

    assert preview.status_code == 200, preview.text
    body = preview.json()
    assert body["stats"]["valid_records"] == 2
    by_no = {sample["employee_no"]: sample["values"] for sample in body["samples"]}
    assert by_no["0001"] == {"phone_allowance": "0.00", "social_this": "-123.00"}
    assert by_no["E001"] == {"phone_allowance": "100.00", "social_this": "0.00"}
    assert any(
        item["employee_id"] == str(zero_padded.id)
        for item in body["impact"]["added"]["employees"]
    )


def test_preview_reports_unlocked_attendance_without_blocking_import(
    client: TestClient,
    superuser_token_headers: dict[str, str],
    db: Session,
) -> None:
    fixture = Fixture(db)
    create_attendance_month(
        db,
        company_id=fixture.company.id,
        month=MONTH_DATE,
        status=AttendanceMonthStatus.CALCULATED,
        is_stale=False,
    )

    preview = preview_text(
        client, superuser_token_headers, fixture, "工号,话费\nE001,100"
    )

    assert preview.status_code == 200, preview.text
    body = preview.json()
    assert body["attendance_coverage"]["status"] == "unlocked"
    assert body["attendance_coverage"]["missing"]["count"] == 0
    assert body["can_commit"] is True

    history = client.get(
        IMPORTS_URL,
        headers=superuser_token_headers,
        params={"company_id": str(fixture.company.id), "month": MONTH},
    )
    context = history.json()["month"]
    assert context["attendance_status"] == "unlocked"
    assert context["attendance_sample"] is None


def test_custom_import_field_is_accepted_by_preview_and_commit(
    client: TestClient,
    superuser_token_headers: dict[str, str],
    db: Session,
) -> None:
    fixture = Fixture(db)
    created = client.post(
        f"{settings.API_V1_STR}/payroll/field-defs/",
        headers=superuser_token_headers,
        json={
            "field_key": "meal_allowance",
            "label": "餐补",
            "category": "addon",
            "calc_mode": "import",
        },
    )
    assert created.status_code == 201, created.text

    preview = preview_text(
        client,
        superuser_token_headers,
        fixture,
        "工号,餐补\nE001,300",
    )
    assert preview.status_code == 200, preview.text
    body = preview.json()
    assert body["batch"]["column_mapping"] == {
        "employee_no": "工号",
        "meal_allowance": "餐补",
    }
    assert body["samples"][0]["values"] == {"meal_allowance": "300.00"}
    assert body["can_commit"] is True

    committed = commit(client, superuser_token_headers, body["batch"]["id"])
    assert committed.status_code == 200, committed.text
    value = input_value(db, fixture.company.id, fixture.employee.id, "meal_allowance")
    assert value is not None
    assert value.value == Decimal("300")


def test_tsv_upload_is_parsed_with_the_shared_parser(
    client: TestClient,
    superuser_token_headers: dict[str, str],
    db: Session,
) -> None:
    fixture = Fixture(db)
    response = client.post(
        f"{IMPORTS_URL}/preview",
        headers=superuser_token_headers,
        data={"company_id": str(fixture.company.id), "month": MONTH},
        files={
            "file": (
                "payroll.tsv",
                "工号\t话费\t本期社保\nE001\t100\t-735\n".encode(),
                "text/tab-separated-values",
            )
        },
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["batch"]["source"] == "upload"
    assert body["samples"][0]["values"] == {
        "phone_allowance": "100.00",
        "social_this": "-735.00",
    }


def test_concurrent_commits_produce_one_winner_and_one_conflict(
    client: TestClient,
    superuser_token_headers: dict[str, str],
    db: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import threading
    from concurrent.futures import ThreadPoolExecutor

    from app.core.db import engine
    from app.models import User
    from app.services.payroll import imports as import_service

    fixture = Fixture(db)
    create_payroll_month(db, company=fixture.company, month=MONTH_DATE)
    first = preview_text(
        client, superuser_token_headers, fixture, "工号,话费\nE001,100"
    )
    second = preview_text(
        client, superuser_token_headers, fixture, "工号,话费\nE001,200"
    )
    batch_ids = [first.json()["batch"]["id"], second.json()["batch"]["id"]]
    operator_id = fixture.operator.id

    barrier = threading.Barrier(2)
    thread_local = threading.local()
    original = import_service._current_committed

    def synced_current_committed(session: Session, batch: Any) -> Any:
        result = original(session, batch)
        if not getattr(thread_local, "synced", False):
            thread_local.synced = True
            barrier.wait(timeout=5)
        return result

    monkeypatch.setattr(import_service, "_current_committed", synced_current_committed)

    def run_commit(batch_id: str) -> tuple[str, Any]:
        with Session(engine) as session:
            operator = session.get(User, operator_id)
            assert operator is not None
            try:
                result = import_service.commit_batch(
                    session, uuid.UUID(batch_id), operator=operator
                )
                return ("ok", result.input_version)
            except DomainError as error:
                return ("error", error.code)

    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(run_commit, batch_ids))

    assert ("ok", 1) in results, results
    assert ("error", "import_commit_conflict") in results, results

    db.expire_all()
    month = month_row(db, fixture.company.id)
    assert month is not None and month.input_version == 1
    committed = db.exec(
        select(PayrollImportBatch).where(
            col(PayrollImportBatch.company_id) == fixture.company.id,
            col(PayrollImportBatch.month) == MONTH_DATE,
            col(PayrollImportBatch.status) == PayrollImportBatchStatus.COMMITTED,
        )
    ).all()
    assert len(committed) == 1
    value = input_value(db, fixture.company.id, fixture.employee.id, "phone_allowance")
    assert value is not None
    assert value.value in {Decimal("100"), Decimal("200")}


def test_column_mapping_can_ignore_and_reassign_detected_columns(
    client: TestClient,
    superuser_token_headers: dict[str, str],
    db: Session,
) -> None:
    fixture = Fixture(db)
    response = preview_text(
        client,
        superuser_token_headers,
        fixture,
        "工号,话费,车补\nE001,100,300",
        column_mapping={"phone_allowance": 2, "car_allowance": None},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["batch"]["column_mapping"] == {
        "employee_no": "工号",
        "phone_allowance": "车补",
    }
    assert body["samples"][0]["values"] == {"phone_allowance": "300.00"}
    ignored = {item["column"]: item["kind"] for item in body["ignored_columns"]}
    assert ignored["话费"] == "non_importable"
