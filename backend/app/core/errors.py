import logging
import uuid
from typing import Any, Literal

from fastapi import Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from app.schemas_payroll.common import (
    ConsistencyViolationPublic,
    FormulaErrorPublic,
)

logger = logging.getLogger(__name__)

BlockerType = Literal[
    "company",
    "department",
    "position",
    "cost_center",
    "employee",
    "shift",
    "schedule_plan",
    "roster_entry",
    "compensation_composition",
    "calc_scheme",
    "workday_param",
    "salary_field_def",
    "payroll_global_param",
    "payroll_month",
    "payroll_import_batch",
]

# ``not_found`` is a 404 domain error; upload limits use the standard 413/415
# statuses; expired export artifacts use 410 and missing export jobs 404; every
# other business-rule violation is a 409.
DOMAIN_STATUS_CODES: dict[str, int] = {
    "not_found": 404,
    "export_job_not_found": 404,
    "export_expired": 410,
    "file_too_large": 413,
    "unsupported_file_type": 415,
}


class Blocker(BaseModel):
    """A reference that prevents a delete or deactivate operation."""

    type: BlockerType
    id: uuid.UUID
    code: str
    label: str


class ErrorDetail(BaseModel):
    code: str
    message: str
    field_errors: dict[str, str] = {}
    blockers: list[Blocker] = []
    blocker_count: int = 0
    calc_run_id: uuid.UUID | None = None
    formula_errors: list[FormulaErrorPublic] = []
    violations: list[ConsistencyViolationPublic] = []


class ErrorResponse(BaseModel):
    detail: ErrorDetail


class DomainError(Exception):
    """A business-rule violation with a Chinese, client-safe message.

    ``not_found`` and ``export_job_not_found`` map to HTTP 404,
    ``export_expired`` to 410, ``file_too_large`` to 413,
    ``unsupported_file_type`` to 415, and every other domain code to 409.
    Blockers attach to reference/deactivation errors and to payroll
    calculation prerequisites that list every affected employee;
    ``blocker_count`` is None for other codes so the envelope omits them.
    ``calc_run_id`` is present on failed payroll calculation outcomes
    (``calc_run_failed``, ``formula_consistency_failed``, ``calc_timeout``).
    Formula detail errors and consistency violations are emitted only when
    non-empty.
    """

    def __init__(
        self,
        code: str,
        message: str,
        *,
        field_errors: dict[str, str] | None = None,
        blockers: list[Blocker] | None = None,
        blocker_count: int | None = None,
        calc_run_id: uuid.UUID | None = None,
        formula_errors: list[FormulaErrorPublic] | None = None,
        violations: list[ConsistencyViolationPublic] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.field_errors = field_errors or {}
        self.blockers = blockers
        self.blocker_count = blocker_count
        self.calc_run_id = calc_run_id
        self.formula_errors = formula_errors or []
        self.violations = violations or []

    @property
    def status_code(self) -> int:
        return DOMAIN_STATUS_CODES.get(self.code, 409)


def translate_validation_error(error: dict[str, Any]) -> str:
    """Translate a Pydantic validation error into a user-facing Chinese message."""
    error_type = str(error.get("type", ""))
    original_message = str(error.get("msg", ""))
    context: dict[str, Any] = error.get("ctx") or {}

    if error_type == "missing":
        return "此字段为必填项"
    if error_type == "extra_forbidden":
        return "该字段不可修改"
    if error_type == "string_too_short":
        return f"长度不能少于 {context.get('min_length', 1)} 个字符"
    if error_type == "string_too_long":
        return f"长度不能超过 {context.get('max_length')} 个字符"
    if error_type == "string_pattern_mismatch":
        return "格式不正确"
    if error_type in {"string_type", "string_unicode", "bytes_type"}:
        return "请输入文本"
    if error_type == "value_error":
        prefix = "Value error, "
        if original_message.startswith(prefix):
            message = original_message.removeprefix(prefix)
            # Only surface validator messages that are already Chinese.
            if any("一" <= char <= "鿿" for char in message):
                return message
        if "email address" in original_message:
            return "请输入有效的邮箱地址"
    if error_type in {"uuid_parsing", "uuid_type"}:
        return "请输入有效的 UUID"
    if error_type in {"int_parsing", "int_type"}:
        return "请输入有效的整数"
    if error_type in {"float_parsing", "float_type"}:
        return "请输入有效的数字"
    if error_type in {"bool_parsing", "bool_type"}:
        return "请输入有效的布尔值"
    if error_type in {"list_type", "tuple_type", "set_type"}:
        return "请输入列表"
    if error_type == "greater_than_equal":
        return f"不能小于 {context.get('ge')}"
    if error_type == "greater_than":
        return f"必须大于 {context.get('gt')}"
    if error_type == "less_than_equal":
        return f"不能大于 {context.get('le')}"
    if error_type == "less_than":
        return f"必须小于 {context.get('lt')}"
    if error_type in {"dict_type", "model_type"}:
        return "输入格式不正确"
    if error_type == "json_invalid":
        return "请求内容不是有效的 JSON"
    return "输入值无效"


async def validation_exception_handler(
    request: Request, exc: Exception
) -> JSONResponse:
    assert isinstance(exc, RequestValidationError)
    logger.info(
        "Request validation failed for %s %s: %s",
        request.method,
        request.url.path,
        [
            {
                "loc": error.get("loc"),
                "type": error.get("type"),
                "msg": error.get("msg"),
                "ctx": error.get("ctx"),
            }
            for error in exc.errors()
        ],
    )
    errors = []
    for error in exc.errors():
        translated_error = dict(error)
        translated_error["msg"] = translate_validation_error(error)
        errors.append(translated_error)
    return JSONResponse(
        status_code=422,
        content={"detail": jsonable_encoder(errors)},
    )


async def domain_error_handler(request: Request, exc: Exception) -> JSONResponse:
    assert isinstance(exc, DomainError)
    logger.info(
        "Domain error for %s %s: %s %s",
        request.method,
        request.url.path,
        exc.code,
        exc.message,
    )
    detail: dict[str, Any] = {"code": exc.code, "message": exc.message}
    if exc.field_errors:
        detail["field_errors"] = exc.field_errors
    if exc.blockers is not None:
        detail["blockers"] = [
            blocker.model_dump(mode="json") for blocker in exc.blockers
        ]
        detail["blocker_count"] = exc.blocker_count or 0
    if exc.calc_run_id is not None:
        detail["calc_run_id"] = str(exc.calc_run_id)
    if exc.formula_errors:
        detail["formula_errors"] = [
            error.model_dump(mode="json") for error in exc.formula_errors
        ]
    if exc.violations:
        detail["violations"] = [
            violation.model_dump(mode="json") for violation in exc.violations
        ]
    return JSONResponse(
        status_code=exc.status_code,
        content={"detail": detail},
    )
