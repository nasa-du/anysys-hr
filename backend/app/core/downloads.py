"""Shared helpers for authenticated file downloads."""

from urllib.parse import quote

from fastapi.responses import Response

XLSX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def content_disposition(filename: str, ascii_filename: str) -> str:
    """RFC 5987 attachment header with an ASCII fallback filename."""
    return (
        f'attachment; filename="{ascii_filename}"; '
        f"filename*=UTF-8''{quote(filename, safe='')}"
    )


def xlsx_response(*, content: bytes, filename: str, ascii_filename: str) -> Response:
    """Deliver an import template workbook without intermediary caching."""
    return Response(
        content=content,
        media_type=XLSX_MEDIA_TYPE,
        headers={
            "Content-Disposition": content_disposition(filename, ascii_filename),
            "Cache-Control": "no-store",
        },
    )
