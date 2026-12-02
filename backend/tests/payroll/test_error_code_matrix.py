"""The 82-operation payroll error-code matrix (spec 18.4, 18.10, and 21.2).

This module is the single closure gate for the payroll error contract:

* every payroll operation in the OpenAPI document rejects anonymous access
  with the standard 401 envelope;
* every top-level, import-row, import-warning, and formula-detail code is
  referenced by a payroll test or the golden/security corpus; and
* the documented domain-to-HTTP status mapping is unchanged.
"""

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.core.errors import DOMAIN_STATUS_CODES
from app.main import app
from app.services.payroll.errors import (
    FormulaErrorCode,
    ImportRowErrorCode,
    ImportWarningCode,
    PayrollErrorCode,
)

BACKEND_DIR = Path(__file__).resolve().parents[2]
REPO_DIR = BACKEND_DIR.parent
HTTP_METHODS = frozenset({"get", "post", "put", "patch", "delete"})
# ADR-0012 fixed 81 operations; the help module adds the payroll import
# template download (H3), so the payroll API surface is now 82 operations.
EXPECTED_OPERATIONS = 82
PLACEHOLDER_UUID = "00000000-0000-0000-0000-000000000000"


def _payroll_operations() -> list[tuple[str, str]]:
    operations: list[tuple[str, str]] = []
    for path, path_item in app.openapi()["paths"].items():
        if not path.startswith("/api/v1/payroll"):
            continue
        for method in path_item:
            if method in HTTP_METHODS:
                operations.append((method.upper(), path))
    return sorted(operations)


def _request_path(path: str) -> str:
    path = path.replace("{month}", "2026-09")
    while "{" in path:
        start = path.index("{")
        end = path.index("}", start)
        path = path[:start] + PLACEHOLDER_UUID + path[end + 1 :]
    return path


def _coverage_text() -> str:
    test_sources = "\n".join(
        source.read_text(encoding="utf-8")
        for source in (BACKEND_DIR / "tests").rglob("*.py")
        # This module's own parametrization must not satisfy the coverage scan.
        if source.name != "test_error_code_matrix.py"
    )
    corpus = "\n".join(
        source.read_text(encoding="utf-8")
        for source in (REPO_DIR / "docs" / "specs" / "payroll-golden-cases").rglob(
            "*.json"
        )
    )
    return f"{test_sources}\n{corpus}"


COVERAGE_TEXT = _coverage_text()

ERROR_CODES = [
    (enum.__name__, member.value, f"{enum.__name__}.{member.name}")
    for enum in (
        PayrollErrorCode,
        ImportRowErrorCode,
        ImportWarningCode,
        FormulaErrorCode,
    )
    for member in enum
]


def test_payroll_exposes_exactly_eighty_two_operations() -> None:
    assert len(_payroll_operations()) == EXPECTED_OPERATIONS


def test_every_payroll_operation_requires_authentication(
    client: TestClient,
) -> None:
    failures: list[str] = []
    for method, path in _payroll_operations():
        response = client.request(method, _request_path(path))
        if response.status_code != 401:
            failures.append(f"{method} {path} -> {response.status_code}")
    assert failures == [], "operations not returning 401: " + ", ".join(failures)


def test_domain_status_codes_match_the_contract() -> None:
    assert DOMAIN_STATUS_CODES == {
        "not_found": 404,
        "export_job_not_found": 404,
        "export_expired": 410,
        "file_too_large": 413,
        "unsupported_file_type": 415,
    }
    for code in (
        PayrollErrorCode.NOT_FOUND,
        PayrollErrorCode.EXPORT_JOB_NOT_FOUND,
        PayrollErrorCode.EXPORT_EXPIRED,
    ):
        assert code.value in DOMAIN_STATUS_CODES
    # Every other payroll domain code maps to 409 in the error handler; the
    # five exceptional mappings above are the complete override set.


@pytest.mark.parametrize(
    ("enum_name", "code", "constant_name"),
    ERROR_CODES,
    ids=[f"{enum_name}:{code}" for enum_name, code, _constant in ERROR_CODES],
)
def test_every_error_code_is_covered(
    enum_name: str,
    code: str,
    constant_name: str,
) -> None:
    needles = (f'"{code}"', f"'{code}'", constant_name)
    assert any(needle in COVERAGE_TEXT for needle in needles), (
        f"{enum_name}.{code} is not referenced by a payroll test or the "
        "golden/security corpus"
    )
