"""Shared helpers for reading downloaded xlsx workbooks in API tests."""

import io
from typing import Any

from openpyxl import load_workbook

XLSX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def load_rows(content: bytes) -> list[list[Any]]:
    workbook = load_workbook(io.BytesIO(content))
    return [
        ["" if cell.value is None else cell.value for cell in row]
        for row in workbook.active.iter_rows()
    ]


def sheet_comment(content: bytes) -> str | None:
    workbook = load_workbook(io.BytesIO(content))
    comment = workbook.active["A1"].comment
    return comment.text if comment is not None else None
