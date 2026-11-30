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
DEPARTMENT_SUMMARY_TEMPLATE_VERSION = "department-summary-v1"
SHEET_NAME = "工资明细"
NOTE_SHEET_NAME = "说明"
SUMMARY_SHEET_NAME = "部门汇总"

EXCEL_NUMBER_FORMATS: dict[FieldFormat, str] = {
    "money": "#,##0.00",
    "days": "0.0",
    "hours": "0.00",
    "number": "0.####",
}

FIXED_HEADERS: tuple[str, ...] = ("工号", "姓名", "部门", "岗位")

SUMMARY_HEADERS: tuple[str, ...] = (
    "部门",
    "人数",
    "应发工资",
    "本期社保",
    "本期个税",
    "预支工资",
    "实发工资",
)


@dataclass(frozen=True, slots=True)
class DepartmentSummaryExcelRow:
    dept_code: str
    dept_name: str
    level: int
    headcount: int
    gross: Decimal
    social_this: Decimal
    tax: Decimal
    paid_advance: Decimal
    net: Decimal

    @property
    def department_label(self) -> str:
        # The tree table indents by level; the code keeps rows identifiable.
        return f"{'    ' * max(self.level - 1, 0)}{self.dept_code} {self.dept_name}"


@dataclass(frozen=True, slots=True)
class DepartmentSummaryExcelTotal:
    headcount: int
    gross: Decimal
    social_this: Decimal
    tax: Decimal
    paid_advance: Decimal
    net: Decimal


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


def _write_summary_header(detail: Any) -> None:
    detail.append(list(SUMMARY_HEADERS))
    detail.column_dimensions["A"].width = 32
    for index in range(2, len(SUMMARY_HEADERS) + 1):
        detail.column_dimensions[get_column_letter(index)].width = 16


def _write_summary_amounts(
    detail: Any,
    *,
    headcount: int,
    gross: Decimal,
    social_this: Decimal,
    tax: Decimal,
    paid_advance: Decimal,
    net: Decimal,
) -> list[Any]:
    cells: list[Any] = [WriteOnlyCell(detail, value=headcount)]
    for amount in (gross, social_this, tax, paid_advance, net):
        cell = WriteOnlyCell(detail, value=amount)
        cell.number_format = EXCEL_NUMBER_FORMATS["money"]
        cells.append(cell)
    return cells


def render_department_summary_xlsx(
    *,
    rows: list[DepartmentSummaryExcelRow],
    totals: DepartmentSummaryExcelTotal,
    note_rows: list[tuple[str, str]],
) -> bytes:
    """Render the department summary workbook in memory (spec 10.4)."""
    workbook = Workbook(write_only=True)
    detail = workbook.create_sheet(SUMMARY_SHEET_NAME)
    _write_summary_header(detail)

    for row in rows:
        detail.append(
            [
                WriteOnlyCell(detail, value=row.department_label),
                *_write_summary_amounts(
                    detail,
                    headcount=row.headcount,
                    gross=row.gross,
                    social_this=row.social_this,
                    tax=row.tax,
                    paid_advance=row.paid_advance,
                    net=row.net,
                ),
            ]
        )
    detail.append(
        [
            WriteOnlyCell(detail, value="公司合计"),
            *_write_summary_amounts(
                detail,
                headcount=totals.headcount,
                gross=totals.gross,
                social_this=totals.social_this,
                tax=totals.tax,
                paid_advance=totals.paid_advance,
                net=totals.net,
            ),
        ]
    )

    note = workbook.create_sheet(NOTE_SHEET_NAME)
    note.column_dimensions["A"].width = 18
    note.column_dimensions["B"].width = 48
    for note_label, note_value in note_rows:
        note.append([note_label, note_value])

    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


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


def department_summary_filename(month: date) -> str:
    return f"部门汇总-{month.strftime('%Y-%m')}.xlsx"


def department_summary_ascii_filename(month: date) -> str:
    return f"department-summary-{month.strftime('%Y-%m')}.xlsx"


def content_disposition(filename: str, ascii_filename: str) -> str:
    """RFC 5987 attachment header with an ASCII fallback filename."""
    return (
        f'attachment; filename="{ascii_filename}"; '
        f"filename*=UTF-8''{quote(filename, safe='')}"
    )


__all__ = [
    "DEPARTMENT_SUMMARY_TEMPLATE_VERSION",
    "EXCEL_NUMBER_FORMATS",
    "ExcelColumn",
    "ExcelRow",
    "PAYROLL_DETAIL_TEMPLATE_VERSION",
    "SUMMARY_HEADERS",
    "XLSX_MEDIA_TYPE",
    "DepartmentSummaryExcelRow",
    "DepartmentSummaryExcelTotal",
    "content_disposition",
    "department_summary_ascii_filename",
    "department_summary_filename",
    "payroll_detail_ascii_filename",
    "payroll_detail_filename",
    "render_department_summary_xlsx",
    "render_payroll_detail_xlsx",
]
