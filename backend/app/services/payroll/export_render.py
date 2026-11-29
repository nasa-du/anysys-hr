"""Synchronous payroll-detail Excel rendering (spec 10.5).

The workbook has one ``工资明细`` sheet with fixed identity columns followed
by every visible field in global display order, and a ``说明`` sheet recording
the data source and template version. Values are written as numbers with the
field format's Excel number format; hidden fields never reach the workbook.
"""

from __future__ import annotations

import io
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Any
from urllib.parse import quote

from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from openpyxl.utils import get_column_letter

from app.services.payroll.formula.catalog import FieldFormat

XLSX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
PAYROLL_DETAIL_TEMPLATE_VERSION = "payroll-detail-v1"
SHEET_NAME = "工资明细"
NOTE_SHEET_NAME = "说明"

EXCEL_NUMBER_FORMATS: dict[FieldFormat, str] = {
    "money": "#,##0.00",
    "days": "0.0",
    "hours": "0.00",
    "number": "0.####",
}

FIXED_HEADERS: tuple[str, ...] = ("工号", "姓名", "部门", "岗位")


@dataclass(frozen=True, slots=True)
class ExcelColumn:
    field_key: str
    label: str
    format: FieldFormat


@dataclass(frozen=True, slots=True)
class ExcelRow:
    employee_no: str
    employee_name: str
    dept_name: str
    position_name: str
    values: tuple[Decimal | None, ...]


def _write_header(detail: Any, columns: list[ExcelColumn]) -> None:
    detail.freeze_panes = "A2"
    detail.append([*FIXED_HEADERS, *(column.label for column in columns)])
    last_column = get_column_letter(len(FIXED_HEADERS) + len(columns))
    detail.auto_filter.ref = f"A1:{last_column}1"
    detail.column_dimensions["A"].width = 14
    detail.column_dimensions["B"].width = 14
    detail.column_dimensions["C"].width = 18
    detail.column_dimensions["D"].width = 18
    for index in range(len(FIXED_HEADERS) + 1, len(FIXED_HEADERS) + len(columns) + 1):
        detail.column_dimensions[get_column_letter(index)].width = 14


def render_payroll_detail_xlsx(
    *,
    rows: list[ExcelRow],
    columns: list[ExcelColumn],
    note_rows: list[tuple[str, str]],
) -> bytes:
    """Render the payroll detail workbook in memory."""
    workbook = Workbook(write_only=True)
    detail = workbook.create_sheet(SHEET_NAME)
    _write_header(detail, columns)

    for row in rows:
        cells = [
            WriteOnlyCell(detail, value=row.employee_no),
            WriteOnlyCell(detail, value=row.employee_name),
            WriteOnlyCell(detail, value=row.dept_name),
            WriteOnlyCell(detail, value=row.position_name),
        ]
        for column, value in zip(columns, row.values, strict=True):
            cell = WriteOnlyCell(detail, value=value)
            cell.number_format = EXCEL_NUMBER_FORMATS[column.format]
            cells.append(cell)
        detail.append(cells)

    note = workbook.create_sheet(NOTE_SHEET_NAME)
    note.column_dimensions["A"].width = 18
    note.column_dimensions["B"].width = 48
    for note_label, note_value in note_rows:
        note.append([note_label, note_value])

    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def payroll_detail_filename(month: date) -> str:
    return f"工资明细-{month.strftime('%Y-%m')}.xlsx"


def payroll_detail_ascii_filename(month: date) -> str:
    return f"payroll-detail-{month.strftime('%Y-%m')}.xlsx"


def content_disposition(filename: str, ascii_filename: str) -> str:
    """RFC 5987 attachment header with an ASCII fallback filename."""
    return (
        f'attachment; filename="{ascii_filename}"; '
        f"filename*=UTF-8''{quote(filename, safe='')}"
    )


__all__ = [
    "EXCEL_NUMBER_FORMATS",
    "ExcelColumn",
    "ExcelRow",
    "PAYROLL_DETAIL_TEMPLATE_VERSION",
    "XLSX_MEDIA_TYPE",
    "content_disposition",
    "payroll_detail_ascii_filename",
    "payroll_detail_filename",
    "render_payroll_detail_xlsx",
]
