"""Payroll import template download API (help module H3).

Seam: ``GET /api/v1/payroll/imports/template``. Headers come from the same
column registry the import parser uses, so every active importable salary
field — standard or custom — maps without overrides. The sample variant adds
three placeholder rows with simple amounts; payroll templates carry no date
columns, so the file never changes with the current month.
"""

import io
import uuid
from typing import Any
from urllib.parse import unquote

import pytest
from fastapi.testclient import TestClient
from httpx import Response
from openpyxl import load_workbook
from sqlmodel import Session

from app.core.config import settings
from app.services.importing import parsing as import_parsing
from app.services.payroll import import_columns
from tests.utils.factories import create_company
from tests.utils.xlsx import XLSX_MEDIA_TYPE, load_rows, sheet_comment

IMPORTS_URL = f"{settings.API_V1_STR}/payroll/imports"
TEMPLATE_URL = f"{IMPORTS_URL}/template"
FIELD_DEFS_URL = f"{settings.API_V1_STR}/payroll/field-defs/"

# The nine payroll-owned system import fields in display order. Attendance
# fields such as 考勤扣款 are recognized by the parser but never write values,
# so they are not template columns.
STANDARD_HEADERS = [
    "工号",
    "姓名",
    "话费",
    "车补",
    "其他",
    "生产奖",
    "提成",
    "行政扣减",
    "本期社保",
    "本期个税",
    "已发",
]

PLACEHOLDER_EMPLOYEES = [
    ("DEMO001", "示例员工一"),
    ("DEMO002", "示例员工二"),
    ("DEMO003", "示例员工三"),
]


def fetch_template(
    client: TestClient,
    headers: dict[str, str],
    *,
    company_id: uuid.UUID,
    variant: str,
) -> Response:
    return client.get(
        TEMPLATE_URL,
        headers=headers,
        params={"company_id": str(company_id), "variant": variant},
    )


def create_custom_import_field(
    client: TestClient,
    headers: dict[str, str],
    *,
    field_key: str = "meal_allowance",
    label: str = "餐补",
) -> dict[str, Any]:
    response = client.post(
        FIELD_DEFS_URL,
        headers=headers,
        json={
            "field_key": field_key,
            "label": label,
            "category": "addon",
            "calc_mode": "import",
        },
    )
    assert response.status_code == 201, response.text
    body: dict[str, Any] = response.json()
    return body


@pytest.mark.parametrize("variant", ["blank", "sample"])
def test_template_downloads_a_single_sheet_workbook(
    client: TestClient,
    superuser_token_headers: dict[str, str],
    db: Session,
    variant: str,
) -> None:
    company = create_company(db)

    response = fetch_template(
        client,
        superuser_token_headers,
        company_id=company.id,
        variant=variant,
    )

    assert response.status_code == 200, response.text
    assert response.content[:2] == b"PK"
    assert response.headers["content-type"] == XLSX_MEDIA_TYPE
    assert response.headers["cache-control"] == "no-store"

    disposition = response.headers["content-disposition"]
    assert disposition.startswith("attachment;")
    assert 'filename="' in disposition
    encoded_name = disposition.split("filename*=UTF-8''", 1)[1]
    expected_variant = "空白" if variant == "blank" else "示例数据"
    assert unquote(encoded_name) == f"薪资月度输入模板-{expected_variant}.xlsx"

    workbook = load_workbook(io.BytesIO(response.content))
    assert workbook.sheetnames == ["薪资月度输入"]
    assert [cell.value for cell in workbook.active[1]] == STANDARD_HEADERS


def test_blank_template_has_only_a_header_row(
    client: TestClient,
    superuser_token_headers: dict[str, str],
    db: Session,
) -> None:
    company = create_company(db)

    response = fetch_template(
        client,
        superuser_token_headers,
        company_id=company.id,
        variant="blank",
    )

    assert response.status_code == 200, response.text
    rows = load_rows(response.content)
    assert rows == [STANDARD_HEADERS]
    assert sheet_comment(response.content) is None


def test_sample_template_has_three_placeholder_rows(
    client: TestClient,
    superuser_token_headers: dict[str, str],
    db: Session,
) -> None:
    company = create_company(db)

    response = fetch_template(
        client,
        superuser_token_headers,
        company_id=company.id,
        variant="sample",
    )

    assert response.status_code == 200, response.text
    rows = load_rows(response.content)
    assert rows[0] == STANDARD_HEADERS
    sample_rows = rows[1:]
    assert len(sample_rows) == 3
    assert [(row[0], row[1]) for row in sample_rows] == PLACEHOLDER_EMPLOYEES

    for row in sample_rows:
        assert len(row) == len(STANDARD_HEADERS)
        for amount in row[2:]:
            assert isinstance(amount, str)
            assert amount.strip() != ""

    comment = sheet_comment(response.content)
    assert comment is not None
    assert "上传前替换" in comment


@pytest.mark.parametrize("variant", ["blank", "sample"])
def test_templates_map_through_the_parser_without_overrides(
    client: TestClient,
    superuser_token_headers: dict[str, str],
    db: Session,
    variant: str,
) -> None:
    company = create_company(db)

    response = fetch_template(
        client,
        superuser_token_headers,
        company_id=company.id,
        variant=variant,
    )
    assert response.status_code == 200, response.text

    parsed = import_parsing.parse_upload(
        content=response.content,
        file_name=f"payroll-{variant}.xlsx",
    )
    registry = import_columns.build_registry(db)
    table = import_columns.detect_table(parsed.rows, registry)

    assert table.header_row_number == 1
    assert len(table.data_rows) == (3 if variant == "sample" else 0)
    assert table.mapping_snapshot["employee_no"] == "工号"
    assert table.mapping_snapshot["employee_name"] == "姓名"
    assert set(table.importable_fields) == {
        spec.field_key for spec in registry.importable
    }
    assert table.ignored_columns == []


@pytest.mark.parametrize("variant", ["blank", "sample"])
def test_template_includes_active_custom_import_fields(
    client: TestClient,
    superuser_token_headers: dict[str, str],
    db: Session,
    variant: str,
) -> None:
    company = create_company(db)
    create_custom_import_field(client, superuser_token_headers)

    response = fetch_template(
        client,
        superuser_token_headers,
        company_id=company.id,
        variant=variant,
    )

    assert response.status_code == 200, response.text
    rows = load_rows(response.content)
    assert rows[0] == [*STANDARD_HEADERS, "餐补"]
    if variant == "sample":
        assert all(row[-1].strip() != "" for row in rows[1:])


def test_inactive_custom_import_field_is_not_a_template_column(
    client: TestClient,
    superuser_token_headers: dict[str, str],
    db: Session,
) -> None:
    company = create_company(db)
    field = create_custom_import_field(client, superuser_token_headers)
    disabled = client.patch(
        f"{FIELD_DEFS_URL}{field['id']}",
        headers=superuser_token_headers,
        json={"is_active": False, "base_revision_no": field["revision_no"]},
    )
    assert disabled.status_code == 200, disabled.text

    response = fetch_template(
        client,
        superuser_token_headers,
        company_id=company.id,
        variant="blank",
    )

    assert response.status_code == 200, response.text
    assert load_rows(response.content)[0] == STANDARD_HEADERS


def test_template_endpoint_requires_authentication(client: TestClient) -> None:
    response = client.get(
        TEMPLATE_URL,
        params={"company_id": str(uuid.uuid7()), "variant": "blank"},
    )

    assert response.status_code == 401
    assert response.json() == {"detail": "未登录或登录状态已过期"}


def test_unknown_company_returns_404(
    client: TestClient,
    superuser_token_headers: dict[str, str],
) -> None:
    response = fetch_template(
        client,
        superuser_token_headers,
        company_id=uuid.uuid7(),
        variant="blank",
    )

    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "not_found"


@pytest.mark.parametrize(
    ("company_key", "variant"),
    [
        ("valid", "full"),
        ("valid", None),
        ("malformed", "blank"),
        (None, "blank"),
    ],
)
def test_invalid_template_parameters_return_422(
    client: TestClient,
    superuser_token_headers: dict[str, str],
    db: Session,
    company_key: str | None,
    variant: str | None,
) -> None:
    params: dict[str, str] = {}
    if company_key == "valid":
        params["company_id"] = str(create_company(db).id)
    elif company_key == "malformed":
        params["company_id"] = "not-a-uuid"
    if variant is not None:
        params["variant"] = variant

    response = client.get(TEMPLATE_URL, headers=superuser_token_headers, params=params)

    assert response.status_code == 422
