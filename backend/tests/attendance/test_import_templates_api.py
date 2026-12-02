"""Attendance import template download API (help module H2).

Seam: ``GET /api/v1/attendance/imports/template``. Each of the four attendance
data types can be downloaded as a header-only workbook or as a three-row sample
workbook whose headers map through the real import parser without overrides.
"""

import io
from datetime import date
from typing import Any
from urllib.parse import unquote

import pytest
from fastapi.testclient import TestClient
from httpx import Response
from openpyxl import load_workbook

from app.core.config import settings
from app.enums import ImportDataType
from app.services.attendance import import_mapping, import_parsing
from app.services.attendance import import_template as import_template_service

IMPORTS_URL = f"{settings.API_V1_STR}/attendance/imports"
TEMPLATE_URL = f"{IMPORTS_URL}/template"

XLSX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

# Expected header labels: the parser's preferred alias for every template
# field. The columns themselves come from the help-module spec (required plus
# common optional); the labels must stay parser-recognizable.
EXPECTED_HEADERS: dict[str, list[str]] = {
    "punch": ["工号", "姓名", "部门", "考勤日期", "打卡时间", "打卡结果"],
    "trip": [
        "出差人",
        "出差人部门",
        "开始时间",
        "结束时间",
        "出差天数",
        "外出事由",
        "审批结果",
    ],
    "ot": [
        "创建人",
        "部门",
        "加班开始时间",
        "加班结束时间",
        "加班时长（天/小时）",
        "加班原因",
        "审批结果",
    ],
    "leave": [
        "创建人",
        "部门",
        "请假类型",
        "请假天数",
        "休息开始时间",
        "休息结束时间",
        "上班开始时间",
        "上班结束时间",
        "结余补休天数",
        "请假说明",
        "审批结果",
    ],
}

EXPECTED_FILE_STEMS: dict[str, str] = {
    "punch": "打卡导入模板",
    "trip": "外出-出差导入模板",
    "ot": "加班单导入模板",
    "leave": "请假-补休导入模板",
}

PLACEHOLDER_NAMES = ["示例员工一", "示例员工二", "示例员工三"]
APPROVED = "审批通过"


def load_rows(content: bytes) -> list[list[Any]]:
    workbook = load_workbook(io.BytesIO(content))
    return [
        ["" if cell.value is None else cell.value for cell in row]
        for row in workbook.active.iter_rows()
    ]


def rows_by_header(rows: list[list[Any]]) -> dict[str, tuple[Any, ...]]:
    headers, sample_rows = rows[0], rows[1:]
    return dict(zip(headers, zip(*sample_rows, strict=True), strict=True))


def sheet_comment(content: bytes) -> str | None:
    workbook = load_workbook(io.BytesIO(content))
    comment = workbook.active["A1"].comment
    return comment.text if comment is not None else None


def fetch_template(
    client: TestClient,
    headers: dict[str, str] | None,
    *,
    data_type: str,
    variant: str,
) -> Response:
    return client.get(
        TEMPLATE_URL,
        headers=headers,
        params={"data_type": data_type, "variant": variant},
    )


@pytest.mark.parametrize("data_type", list(EXPECTED_HEADERS))
@pytest.mark.parametrize("variant", ["blank", "sample"])
def test_template_downloads_a_single_sheet_workbook(
    client: TestClient,
    superuser_token_headers: dict[str, str],
    data_type: str,
    variant: str,
) -> None:
    response = fetch_template(
        client,
        superuser_token_headers,
        data_type=data_type,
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
    assert unquote(encoded_name) == (
        f"{EXPECTED_FILE_STEMS[data_type]}-{expected_variant}.xlsx"
    )

    workbook = load_workbook(io.BytesIO(response.content))
    assert len(workbook.sheetnames) == 1
    sheet = workbook.active
    assert [cell.value for cell in sheet[1]] == EXPECTED_HEADERS[data_type]


@pytest.mark.parametrize("data_type", list(EXPECTED_HEADERS))
def test_blank_templates_have_only_a_header_row(
    client: TestClient,
    superuser_token_headers: dict[str, str],
    data_type: str,
) -> None:
    response = fetch_template(
        client,
        superuser_token_headers,
        data_type=data_type,
        variant="blank",
    )

    assert response.status_code == 200, response.text
    rows = load_rows(response.content)
    assert len(rows) == 1
    assert sheet_comment(response.content) is None


@pytest.mark.parametrize("data_type", list(EXPECTED_HEADERS))
def test_sample_templates_have_three_placeholder_rows(
    client: TestClient,
    superuser_token_headers: dict[str, str],
    data_type: str,
) -> None:
    response = fetch_template(
        client,
        superuser_token_headers,
        data_type=data_type,
        variant="sample",
    )

    assert response.status_code == 200, response.text
    rows = load_rows(response.content)
    sample_rows = rows[1:]
    assert len(sample_rows) == 3

    by_header = rows_by_header(rows)
    name_header = "姓名" if data_type == "punch" else "创建人"
    if data_type == "trip":
        name_header = "出差人"
    assert list(by_header[name_header]) == PLACEHOLDER_NAMES

    if data_type == "punch":
        assert list(by_header["工号"]) == ["DEMO001", "DEMO002", "DEMO003"]
        assert list(by_header["打卡结果"]) == ["正常", "正常", "正常"]
    else:
        assert list(by_header["审批结果"]) == [APPROVED, APPROVED, APPROVED]


@pytest.mark.parametrize(
    ("data_type", "columns", "expected"),
    [
        ("punch", ("考勤日期", "打卡时间"), "2026-02-01"),
        ("trip", ("开始时间", "结束时间"), "2026-02-02"),
        ("ot", ("加班开始时间", "加班结束时间"), "2026-02-03"),
        ("leave", ("休息开始时间", "休息结束时间"), "2026-02-03"),
    ],
)
def test_sample_dates_use_the_current_shanghai_month(
    client: TestClient,
    superuser_token_headers: dict[str, str],
    monkeypatch: pytest.MonkeyPatch,
    data_type: str,
    columns: tuple[str, str],
    expected: str,
) -> None:
    monkeypatch.setattr(
        import_template_service, "shanghai_today", lambda: date(2026, 2, 15)
    )
    response = fetch_template(
        client,
        superuser_token_headers,
        data_type=data_type,
        variant="sample",
    )

    assert response.status_code == 200, response.text
    rows = load_rows(response.content)
    by_header = rows_by_header(rows)
    for column in columns:
        assert all(
            isinstance(value, str) and value.startswith(expected)
            for value in by_header[column]
        ), by_header[column]


def test_sample_first_header_cell_explains_replacement(
    client: TestClient,
    superuser_token_headers: dict[str, str],
) -> None:
    response = fetch_template(
        client,
        superuser_token_headers,
        data_type="punch",
        variant="sample",
    )

    assert response.status_code == 200, response.text
    comment = sheet_comment(response.content)
    assert comment is not None
    assert "上传前替换" in comment


@pytest.mark.parametrize("data_type", list(EXPECTED_HEADERS))
@pytest.mark.parametrize("variant", ["blank", "sample"])
def test_templates_map_through_the_parser_without_overrides(
    client: TestClient,
    superuser_token_headers: dict[str, str],
    data_type: str,
    variant: str,
) -> None:
    response = fetch_template(
        client,
        superuser_token_headers,
        data_type=data_type,
        variant=variant,
    )
    assert response.status_code == 200, response.text

    parsed = import_parsing.parse_upload(
        content=response.content,
        file_name=f"{data_type}-{variant}.xlsx",
    )
    table = import_mapping.detect_header(parsed, ImportDataType(data_type))

    assert table.header_row_number == 1
    assert len(table.data_rows) == (3 if variant == "sample" else 0)
    required = {
        field
        for field, spec in import_mapping.CANONICAL_MAPPINGS[
            ImportDataType(data_type)
        ].items()
        if spec.required
    }
    assert required <= set(table.mapping)


def test_template_endpoint_requires_authentication(client: TestClient) -> None:
    response = client.get(
        TEMPLATE_URL, params={"data_type": "punch", "variant": "blank"}
    )

    assert response.status_code == 401
    assert response.json() == {"detail": "未登录或登录状态已过期"}


@pytest.mark.parametrize(
    "params",
    [
        {"data_type": "payroll", "variant": "blank"},
        {"data_type": "punch", "variant": "full"},
        {"variant": "blank"},
        {"data_type": "punch"},
    ],
)
def test_invalid_template_parameters_return_422(
    client: TestClient,
    superuser_token_headers: dict[str, str],
    params: dict[str, str],
) -> None:
    response = client.get(TEMPLATE_URL, headers=superuser_token_headers, params=params)

    assert response.status_code == 422
