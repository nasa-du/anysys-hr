"""Shared helpers for authenticated file downloads."""

from urllib.parse import quote

XLSX_MEDIA_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


def content_disposition(filename: str, ascii_filename: str) -> str:
    """RFC 5987 attachment header with an ASCII fallback filename."""
    return (
        f'attachment; filename="{ascii_filename}"; '
        f"filename*=UTF-8''{quote(filename, safe='')}"
    )
