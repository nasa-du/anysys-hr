"""Pure calculation kernel contracts (payroll spec 6.6, 6.7, and 8.5).

Seam: ``app.services.payroll.calc.kernel.run_calculation`` over the frozen
contracts in ``calc.contracts``. The tests build contracts from the approved
payroll golden-case fixtures, so expected values come from the spec rather
than from the implementation.
"""

import time
import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any

import pytest

from app.enums import PayrollResultSource, SalaryFieldCalcMode
from app.services.payroll.calc.contracts import (
    COMPOSITION_AMOUNT_KEYS,
    WORKDAY_PARAM_KEYS,
    AttendanceContract,
    AttendanceValues,
    CalculationRequest,
    CompositionContract,
    ConfigContract,
    ConfigField,
    EmployeeContract,
    InputContract,
    InputValueContract,
    PathNode,
    PositionContract,
    SchemeContract,
    WorkdayContract,
    decimal_text,
)
from app.services.payroll.calc.kernel import (
    CalculationTimeout,
    run_calculation,
    summary_payload,
)
from app.services.payroll.errors import FormulaErrorCode
from app.services.payroll.formula import ENGINE_VERSION, formula_hash
from app.services.payroll.formula.catalog import ATTENDANCE_FIELD_KEYS
from tests.payroll.golden_fixtures import (
    GOLDEN_DIR,
    catalog_for_case,
    load_json,
    params_for_case,
)
from tests.utils.source_imports import imported_modules

CASES_DIR = GOLDEN_DIR / "cases"
MONTH = date(2026, 9, 1)
LOCKED_AT = datetime(2026, 10, 5, 2, 0, tzinfo=UTC)

DEFAULT_ATTENDANCE = {
    "weekday_full": "21.0",
    "weekend_full": "9.0",
    "weekday_attended": "20.0",
    "weekend_attended": "8.0",
    "paid_leave_days": "1.0",
    "ot_weekday_hours": "10.00",
    "ot_weekend_hours": "6.00",
    "ot_holiday_hours": "0.00",
    "attendance_deduct": "-50.00",
}


def _case(name: str) -> dict[str, Any]:
    return load_json(CASES_DIR / f"{name}.json")


def _dec(value: Any) -> Decimal:
    return Decimal(str(value))


def build_request(
    case: dict[str, Any],
    *,
    employee_count: int = 1,
    monthly_overrides: dict[str, tuple[str, PayrollResultSource]] | None = None,
    omit_composition: str | None = None,
    config_stale: bool = False,
    deadline_at: float | None = None,
    max_entries: int = 100,
    out_of_scope_employee_ids: tuple[uuid.UUID, ...] = (),
) -> CalculationRequest:
    values = case["input"].get("values", {})
    params = params_for_case(case)
    catalog = catalog_for_case(case)
    fields = tuple(
        ConfigField(field_def_id=uuid.uuid7(), meta=meta) for meta in catalog.fields
    )
    scheme_id = uuid.uuid7()
    overrides = dict(case["input"].get("formula_overrides", {}))
    effective = {
        meta.field_key: overrides.get(meta.field_key) or meta.default_formula or ""
        for meta in catalog.formula_fields()
    }
    scheme = SchemeContract(
        id=scheme_id,
        calc_code="STD",
        calc_name="标准计算方案",
        is_active=True,
        overrides=overrides,
        effective_formulas=effective,
        formula_hash=formula_hash(effective),
    )
    workday = WorkdayContract(
        id=uuid.uuid7(),
        workday_code="STD",
        workday_name="标准工时",
        is_active=True,
        **{key: params[key] for key in WORKDAY_PARAM_KEYS},
    )
    amounts = {
        key: _dec(values[key])
        for key in COMPOSITION_AMOUNT_KEYS
        if key in values and key != omit_composition
    }
    composition = CompositionContract(
        id=uuid.uuid7(),
        comp_code="STD",
        comp_name="标准薪资构成",
        version_no=1,
        is_active=True,
        amounts=amounts,
    )
    position = PositionContract(
        id=uuid.uuid7(),
        position_code="POS-1",
        position_name="标准岗位",
        calc_scheme_id=scheme.id,
        workday_param_id=workday.id,
        workday=workday,
        composition=composition,
    )
    employees = tuple(
        EmployeeContract(
            employee_id=uuid.uuid7(),
            employee_no=f"E{index + 1:04d}",
            employee_name=f"员工{index + 1}",
            dept_id=uuid.uuid7(),
            dept_code="D1",
            dept_name="总部",
            dept_path=(PathNode(id=uuid.uuid7(), code="D1", name="总部"),),
            position_id=position.id,
            position_code=position.position_code,
            position_name=position.position_name,
            cost_org_id=None,
            cost_org_code=None,
            cost_org_name=None,
            cost_org_path=(),
            calc_scheme_id=scheme.id,
        )
        for index in range(employee_count)
    )
    attendance_values = AttendanceValues(
        **{
            key: _dec(values.get(key, DEFAULT_ATTENDANCE[key]))
            for key in ATTENDANCE_FIELD_KEYS
        }
    )
    attendance = AttendanceContract(
        attendance_month_id=uuid.uuid7(),
        attendance_snapshot_id=uuid.uuid7(),
        attendance_snapshot_version=3,
        attendance_calc_run_id=uuid.uuid7(),
        calc_version="attendance-calc-v1",
        rules_version="rules-2026.09",
        locked_at=LOCKED_AT,
        employees={employee.employee_id: attendance_values for employee in employees},
    )
    monthly: dict[uuid.UUID, dict[str, InputValueContract]] = {}
    for employee in employees:
        employee_values: dict[str, InputValueContract] = {}
        for meta in catalog.fields:
            if (
                not meta.is_active
                or meta.calc_mode is not SalaryFieldCalcMode.IMPORT
                or meta.field_key in ATTENDANCE_FIELD_KEYS
            ):
                continue
            override = (monthly_overrides or {}).get(meta.field_key)
            if override is not None:
                employee_values[meta.field_key] = InputValueContract(
                    value=Decimal(override[0]), source=override[1]
                )
            elif meta.field_key in values:
                employee_values[meta.field_key] = InputValueContract(
                    value=_dec(values[meta.field_key]),
                    source=PayrollResultSource.IMPORT,
                )
        monthly[employee.employee_id] = employee_values
    inputs = InputContract(
        input_version=4,
        employee_ids=tuple(employee.employee_id for employee in employees),
        values=monthly,
        out_of_scope_employee_ids=out_of_scope_employee_ids,
    )
    return CalculationRequest(
        company_id=uuid.uuid7(),
        month=MONTH,
        employees=employees,
        config=ConfigContract(
            schema_version=1,
            engine_version=ENGINE_VERSION,
            config_revision_vector={},
            catalog=catalog,
            fields=fields,
            global_params={
                key: value
                for key, value in params.items()
                if key not in WORKDAY_PARAM_KEYS
            },
            schemes={scheme.id: scheme},
            positions={position.id: position},
        ),
        inputs=inputs,
        attendance=attendance,
        config_stale=config_stale,
        deadline_at=deadline_at,
        max_entries=max_entries,
    )


def _result_values(request: CalculationRequest) -> dict[str, Decimal]:
    outcome = run_calculation(request)
    assert outcome.success, (
        outcome.formula_errors,
        outcome.violations,
    )
    assert len(outcome.results) == 1
    return outcome.results[0].values()


def test_default_formulas_match_golden_case_01() -> None:
    case = _case("case-01-default-formulas")
    outcome = run_calculation(build_request(case))

    assert outcome.success
    values = outcome.results[0].values()
    for field_key, expected in case["expected"]["values"].items():
        assert values[field_key] == Decimal(expected), field_key
    assert outcome.violations == ()
    assert outcome.formula_error_count == 0


def test_custom_fields_and_scheme_overrides_match_golden_case_03() -> None:
    case = _case("case-03-custom-fields")
    values = _result_values(build_request(case))

    assert values["seniority_pay"] == Decimal("100.00")
    assert values["night_shift_allowance"] == Decimal("50.00")
    assert values["normal_pay"] == Decimal("5100.00")
    assert values["addon_sum"] == Decimal("481.03")


def test_plan_import_and_fixed_sources_match_golden_case_10() -> None:
    case = _case("case-10-plan-import-fixed")
    request = build_request(case)
    values = _result_values(request)

    assert values["hightemp"] == Decimal("100.00")
    assert values["meal_allowance"] == Decimal("200.00")
    assert values["special_bonus"] == Decimal("300.00")
    assert values["addon_sum"] == Decimal("500.00")

    result = run_calculation(request).results[0]
    by_key = {field.field_key: field for field in result.fields}
    assert by_key["hightemp"].source is PayrollResultSource.PLAN
    assert by_key["meal_allowance"].source is PayrollResultSource.FIXED
    assert by_key["special_bonus"].source is PayrollResultSource.IMPORT
    assert by_key["base_pay"].source is PayrollResultSource.FORMULA
    assert by_key["base_pay"].formula == (
        "ROUND(base_salary / weekday_full * weekday_attended, 2)"
    )
    assert by_key["weekday_full"].source is PayrollResultSource.IMPORT


def test_manual_input_source_is_recorded() -> None:
    request = build_request(
        _case("case-01-default-formulas"),
        monthly_overrides={"phone_allowance": ("100.00", PayrollResultSource.MANUAL)},
    )
    result = run_calculation(request).results[0]
    by_key = {field.field_key: field for field in result.fields}

    assert by_key["phone_allowance"].source is PayrollResultSource.MANUAL


def test_consistency_violations_match_golden_case_08_and_write_no_results() -> None:
    case = _case("case-08-consistency-violations")
    outcome = run_calculation(build_request(case))

    assert not outcome.success
    assert outcome.results == ()
    assert outcome.error_code == "formula_consistency_failed"
    assert outcome.formula_error_count == 0
    assert [
        {
            "check": entry.check,
            "expected": decimal_text(entry.expected),
            "actual": decimal_text(entry.actual),
        }
        for entry in outcome.violations
    ] == case["expected"]["consistency"]
    assert outcome.violation_count == 5


def test_negative_totals_warn_without_failing_the_run() -> None:
    case = _case("case-01-default-formulas")
    case["input"]["values"]["paid_advance"] = "-20000.00"
    outcome = run_calculation(build_request(case))

    assert outcome.success
    negative = [
        warning for warning in outcome.warnings if warning.code == "negative_net"
    ]
    assert len(negative) == 1
    assert negative[0].field_keys == ("net",)
    assert outcome.negative_net_count == 1
    assert outcome.warning_counts["negative_net"] == 1


def test_out_of_scope_input_and_config_stale_are_warnings() -> None:
    ignored = uuid.uuid7()
    outcome = run_calculation(
        build_request(
            _case("case-01-default-formulas"),
            out_of_scope_employee_ids=(ignored,),
            config_stale=True,
        )
    )

    assert outcome.success
    codes = {warning.code for warning in outcome.warnings}
    assert codes == {"out_of_scope_input_ignored", "config_stale"}


def test_coverage_warnings_are_reported() -> None:
    outcome = run_calculation(build_request(_case("case-01-default-formulas")))

    coverage = [
        warning
        for warning in outcome.warnings
        if warning.code == "category_coverage_missing"
    ]
    assert coverage == []


def test_missing_composition_input_fails_with_the_employee_reference() -> None:
    request = build_request(
        _case("case-01-default-formulas"), omit_composition="base_salary"
    )
    outcome = run_calculation(request)

    assert not outcome.success
    assert outcome.results == ()
    assert outcome.error_code == "calc_run_failed"
    assert outcome.formula_error_count == 1
    entry = outcome.formula_errors[0]
    assert entry.error.code.value == "formula_missing_value"
    assert entry.error.field_key == "base_pay"
    assert entry.employee_no == "E0001"


def test_formula_errors_are_collected_up_to_the_cap() -> None:
    case = _case("case-01-default-formulas")
    case["input"]["formula_overrides"] = {
        "base_pay": "1 / (weekday_full - weekday_full)"
    }
    outcome = run_calculation(build_request(case, employee_count=150))

    assert not outcome.success
    assert outcome.formula_error_count == 150
    assert len(outcome.formula_errors) == 100
    assert all(
        entry.error.code is FormulaErrorCode.DIVISION_BY_ZERO
        for entry in outcome.formula_errors
    )


def test_violations_are_collected_up_to_the_cap() -> None:
    outcome = run_calculation(
        build_request(_case("case-08-consistency-violations"), employee_count=120)
    )

    assert not outcome.success
    assert outcome.violation_count == 600
    assert len(outcome.violations) == 100
    assert outcome.violation_count > len(outcome.violations)


def test_timeout_aborts_the_batch() -> None:
    with pytest.raises(CalculationTimeout):
        run_calculation(
            build_request(
                _case("case-01-default-formulas"),
                deadline_at=time.monotonic() - 1,
            )
        )


def test_field_order_is_deterministic() -> None:
    request = build_request(_case("case-01-default-formulas"))
    first = run_calculation(request)
    second = run_calculation(request)

    first_keys = [field.field_key for field in first.results[0].fields]
    second_keys = [field.field_key for field in second.results[0].fields]
    assert first_keys == second_keys
    assert first_keys == [
        meta.field_key for meta in request.config.catalog.fields if meta.is_active
    ]


def test_attendance_source_snapshot_freezes_all_nine_values() -> None:
    outcome = run_calculation(build_request(_case("case-01-default-formulas")))
    source = outcome.results[0].attendance_source

    assert source["schema_version"] == 1
    assert source["attendance_snapshot_version"] == 3
    assert source["calc_version"] == "attendance-calc-v1"
    assert source["locked_at"] == LOCKED_AT.isoformat()
    assert source["values"] == {
        "weekday_full": "21.0",
        "weekend_full": "9.0",
        "weekday_attended": "20.0",
        "weekend_attended": "8.0",
        "paid_leave_days": "1.0",
        "ot_weekday_hours": "10.00",
        "ot_weekend_hours": "6.00",
        "ot_holiday_hours": "0.00",
        "attendance_deduct": "-50.00",
    }


def test_summary_payload_reports_totals_and_failed_run_details() -> None:
    success = run_calculation(build_request(_case("case-01-default-formulas")))
    success_summary = summary_payload(success)

    assert success_summary["employee_count"] == 1
    assert success_summary["result_count"] == 1
    assert success_summary["totals"]["net"] == "14628.16"
    assert "violations" not in success_summary

    failure = run_calculation(build_request(_case("case-08-consistency-violations")))
    failure_summary = summary_payload(failure)
    assert failure_summary["result_count"] == 0
    assert failure_summary["violation_count"] == 5
    assert len(failure_summary["violations"]) == 5
    assert failure_summary["formula_errors"] == []


def test_kernel_imports_no_orm_or_web_framework() -> None:
    from app.services.payroll.calc import contracts, kernel

    for module in (contracts, kernel):
        imported = imported_modules(module)
        assert not any(
            name.startswith(
                ("sqlalchemy", "sqlmodel", "fastapi", "app.models", "app.core.db")
            )
            for name in imported
        ), (module.__name__, imported)


SCHEME_GOLDEN_CASES: tuple[str, ...] = (
    "case-01-default-formulas",
    "case-02-rounding",
    "case-03-custom-fields",
    "case-04-cycle",
    "case-05-lazy-if-and-comparisons",
    "case-06a-unknown-field",
    "case-06b-unknown-parameter",
    "case-06c-division-by-zero",
    "case-06d-missing-value",
    "case-06e-zero-denominator",
    "case-07-scale-violation",
    "case-08-consistency-violations",
    "case-09-negative-adjustments",
    "case-10-plan-import-fixed",
)


@pytest.mark.parametrize("case_name", SCHEME_GOLDEN_CASES)
def test_scheme_golden_cases_through_the_kernel(case_name: str) -> None:
    case = _case(case_name)
    expected = case["expected"]
    outcome = run_calculation(build_request(case))

    if "error" in expected:
        expected_error = expected["error"]
        assert not outcome.success
        assert outcome.results == ()
        assert outcome.formula_error_count >= 1
        error = outcome.formula_errors[0].error
        assert error.code.value == expected_error["code"], error.message
        if "field_key" in expected_error:
            assert error.field_key == expected_error["field_key"]
        if "position" in expected_error:
            assert error.position == expected_error["position"]
        if "path" in expected_error:
            assert list(error.path or ()) == expected_error["path"]
        return

    expected_consistency = expected.get("consistency")
    if isinstance(expected_consistency, list):
        assert not outcome.success
        assert outcome.results == ()
        assert outcome.error_code == "formula_consistency_failed"
        assert [
            {
                "check": violation.check,
                "expected": decimal_text(violation.expected),
                "actual": decimal_text(violation.actual),
            }
            for violation in outcome.violations
        ] == expected_consistency
        return

    assert outcome.success, (outcome.formula_errors, outcome.violations)
    values = outcome.results[0].values()
    for field_key, expected_value in expected["values"].items():
        assert values[field_key] == Decimal(expected_value), field_key
    assert expected_consistency == "pass"
    assert outcome.violations == ()
