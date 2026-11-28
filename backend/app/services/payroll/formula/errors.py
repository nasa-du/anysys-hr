"""The engine's single error type.

Errors carry a stable domain code, a Chinese message, the field being compiled
or evaluated when known, a zero-based character position, and optional
structured parameters (for example the cycle path or the offending reference).
They never carry a Python traceback.
"""

from collections.abc import Iterable, Mapping
from typing import Any

from app.services.payroll.errors import FORMULA_ERROR_MESSAGES, FormulaErrorCode


class FormulaError(Exception):
    """A stable formula detail error, safe to expose to the client."""

    def __init__(
        self,
        code: FormulaErrorCode,
        *,
        field_key: str | None = None,
        position: int | None = None,
        message: str | None = None,
        params: Mapping[str, Any] | None = None,
        path: Iterable[str] | None = None,
    ) -> None:
        self.code = code
        self.field_key = field_key
        self.position = position
        self.params: dict[str, Any] = dict(params or {})
        self.path: tuple[str, ...] | None = None
        if path is not None:
            self.path = tuple(path)
            self.params.setdefault("path", " -> ".join(self.path))
        self.message = message or FORMULA_ERROR_MESSAGES[code]
        super().__init__(self.message)
