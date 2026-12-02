"""Single-sheet Excel workbooks for downloadable import templates.

The builder is feature-neutral: callers pass the header labels derived from
their parser registry plus optional sample rows. A downloaded template is
always one worksheet so the import wizard never asks the user to choose a
sheet, and an optional comment on the first header cell can explain sample
data without adding a row that would confuse header detection.
"""

import io
from collections.abc import Sequence
from dataclasses import dataclass

from openpyxl import Workbook
from openpyxl.comments import Comment
from openpyxl.utils import get_column_letter

from app.enums import ImportTemplateVariant

_COMMENT_AUTHOR = "AnySys HR"

# Sample workbooks share one placeholder vocabulary across every import type.
# The comment on the first header cell explains the rows without adding an
# explanation row that would confuse header detection.
SAMPLE_COMMENT = "示例数据仅演示格式，上传前替换为本公司员工"
PLACEHOLDER_EMPLOYEES: tuple[tuple[str, str], ...] = (
    ("DEMO001", "示例员工一"),
    ("DEMO002", "示例员工二"),
    ("DEMO003", "示例员工三"),
)

VARIANT_LABELS: dict[ImportTemplateVariant, str] = {
    ImportTemplateVariant.BLANK: "空白",
    ImportTemplateVariant.SAMPLE: "示例数据",
}


@dataclass(frozen=True)
class ImportTemplateFile:
    """A rendered template workbook plus the names used to deliver it."""

    content: bytes
    filename: str
    ascii_filename: str


def render_import_template(
    *,
    sheet_title: str,
    headers: Sequence[str],
    rows: Sequence[Sequence[str]] = (),
    header_comment: str | None = None,
) -> bytes:
    """Render one worksheet with a header row and optional sample rows."""
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = sheet_title
    sheet.append(list(headers))
    if header_comment:
        sheet["A1"].comment = Comment(header_comment, _COMMENT_AUTHOR)
    for row in rows:
        sheet.append(list(row))

    for index, header in enumerate(headers, start=1):
        sheet.column_dimensions[get_column_letter(index)].width = max(
            12, min(40, len(header) * 2 + 4)
        )

    buffer = io.BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()
