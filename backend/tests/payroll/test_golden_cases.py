"""The 17 approved golden cases, executed through the production engine.

Each case loads the shared base fixtures, applies the case's field definitions,
formula overrides, values, and parameters, then compares field-by-field values,
domain errors, and the five consistency checks.
"""

from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from jsonschema import Draft202012Validator

from app.services.payroll.formula import (
    ENGINE_VERSION,
    FormulaError,
    compile_formula,
    evaluate,
    evaluate_scheme,
)
from tests.payroll.golden_fixtures import (
    SCHEMA_PATH,
    case_paths,
    catalog_for_case,
    load_json,
    params_for_case,
)

CASE_PATHS = case_paths()


def _values_for(case: dict[str, Any]) -> dict[str, Decimal]:
    return {
        key: Decimal(value) for key, value in case["input"].get("values", {}).items()
    }


def test_golden_cases_validate_against_the_schema() -> None:
    validator = Draft202012Validator(load_json(SCHEMA_PATH))
    for case_path in CASE_PATHS:
        errors = list(validator.iter_errors(load_json(case_path)))
        assert errors == [], case_path.name


def test_golden_cases_share_the_engine_version() -> None:
    versions = {load_json(path)["engine_version"] for path in CASE_PATHS}
    assert versions == {ENGINE_VERSION}


@pytest.mark.parametrize("case_path", CASE_PATHS, ids=lambda path: path.stem)
def test_golden_case_passes(case_path: Path) -> None:
    case = load_json(case_path)
    catalog = catalog_for_case(case)
    expected = case["expected"]

    try:
        if case["kind"] == "formula":
            compiled = compile_formula(
                case["formula"], field_key="formula_case", catalog=catalog
            )
            value = evaluate(
                compiled.ast,
                values=_values_for(case),
                params=params_for_case(case),
                field_key="formula_case",
            )
            evaluation = None
        else:
            evaluation = evaluate_scheme(
                catalog,
                case["input"].get("formula_overrides", {}),
                inputs=_values_for(case),
                params=params_for_case(case),
            )
            value = None
    except FormulaError as error:
        expected_error = expected.get("error")
        assert expected_error is not None, (
            f"unexpected {error.code}: {error.message} "
            f"(field={error.field_key}, position={error.position})"
        )
        assert error.code.value == expected_error["code"], error.message
        if "field_key" in expected_error:
            assert error.field_key == expected_error["field_key"]
        if "position" in expected_error:
            assert error.position == expected_error["position"]
        if "path" in expected_error:
            assert list(error.path or ()) == expected_error["path"]
        return

    assert "error" not in expected, "expected a formula error but evaluation succeeded"

    if case["kind"] == "formula":
        assert expected["value"] == str(value) or Decimal(expected["value"]) == value
        return

    assert evaluation is not None
    for field_key, expected_value in expected["values"].items():
        assert field_key in evaluation.values, f"missing value for {field_key}"
        assert evaluation.values[field_key] == Decimal(expected_value), (
            f"{field_key}: {evaluation.values[field_key]} != {expected_value}"
        )

    expected_consistency = expected.get("consistency")
    if expected_consistency == "pass":
        assert evaluation.violations == ()
    elif expected_consistency is not None:
        actual = [
            {
                "check": violation.check,
                "expected": str(violation.expected),
                "actual": str(violation.actual),
            }
            for violation in evaluation.violations
        ]
        assert [
            {
                "check": item["check"],
                "expected": item["expected"],
                "actual": item["actual"],
            }
            for item in actual
        ] == expected_consistency, (
            "expected " + str(expected_consistency) + " but got " + str(actual)
        )
