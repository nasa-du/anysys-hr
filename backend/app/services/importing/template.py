"""Single-sheet Excel workbooks for downloadable import templates.

The builder is feature-neutral: callers pass the header labels derived from
their parser registry plus optional sample rows. A downloaded template is
always one worksheet so the import wizard never asks the user to choose a
sheet, and an optional comment on the first header cell can explain sample
data without adding a row that would confuse header detection.
"""

import io
from collections.abc import Sequence

from openpyxl import Workbook
from openpyxl.comments import Comment
from openpyxl.utils import get_column_letter

_COMMENT_AUTHOR = "AnySys HR"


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
