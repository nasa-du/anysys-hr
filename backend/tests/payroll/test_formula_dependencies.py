"""Dependency graph, cycle detection, scheme evaluation, and consistency checks.

These are parser/evaluator-level contracts with no database involvement. The
expected numbers are worked examples from the payroll specification's default
formula semantics.
"""

from decimal import Decimal

import pytest

from app.enums import SalaryFieldCalcMode, SalaryFieldCategory
from app.services.payroll.errors import FormulaErrorCode
from app.services.payroll.formula import (
    FieldCatalog,
    FieldMeta,
    FormulaError,
    compile_formula_set,
    evaluate_prepared,
    evaluate_prepared_partial,
    evaluate_scheme,
    prepare_scheme,
)
from app.services.payroll.formula.dependencies import (
    category_coverage_warnings,
    consistency_check_results,
    consistency_violations,
)

CATEGORY = SalaryFieldCategory
MODE = SalaryFieldCalcMode


def _field(
    field_key: str,
    *,
    category: SalaryFieldCategory = CATEGORY.REFERENCE,
    calc_mode: SalaryFieldCalcMode = MODE.FORMULA,
    display_order: int = 100,
    source_key: str | None = None,
    default_formula: str | None = None,
    fixed_value: Decimal | None = None,
    is_active: bool = True,
) -> FieldMeta:
    return FieldMeta(
        field_key=field_key,
        label=field_key,
        category=category,
        calc_mode=calc_mode,
        source_key=source_key,
        default_formula=default_formula,
        fixed_value=fixed_value,
        display_order=display_order,
        is_active=is_active,
    )


def _salary_catalog() -> FieldCatalog:
    return FieldCatalog(
        fields=(
            _field(
                "weekday_full",
                calc_mode=MODE.IMPORT,
                display_order=2,
            ),
            _field(
                "weekday_attended",
                calc_mode=MODE.IMPORT,
                display_order=3,
            ),
            _field(
                "hightemp",
                category=CATEGORY.EARNING,
                calc_mode=MODE.PLAN,
                source_key="hightemp_subsidy",
                display_order=20,
            ),
            _field(
                "phone_allowance",
                category=CATEGORY.ADDON,
                calc_mode=MODE.IMPORT,
                source_key="phone_allowance",
                display_order=15,
            ),
            _field(
                "social_this",
                category=CATEGORY.DEDUCTION,
                calc_mode=MODE.IMPORT,
                source_key="social_this",
                display_order=12,
            ),
            _field(
                "base_pay",
                category=CATEGORY.EARNING,
                display_order=10,
                default_formula=(
                    "ROUND(base_salary / weekday_full * weekday_attended, 2)"
                ),
            ),
            _field(
                "normal_pay",
                category=CATEGORY.TOTAL,
                display_order=30,
                default_formula="ROUND(base_pay + hightemp, 2)",
            ),
            _field(
                "addon_sum",
                category=CATEGORY.TOTAL,
                display_order=40,
                default_formula="ROUND(SUM(phone_allowance), 2)",
            ),
            _field(
                "gross",
                category=CATEGORY.TOTAL,
                display_order=50,
                default_formula="ROUND(normal_pay + addon_sum, 2)",
            ),
            _field(
                "deduct_sum",
                category=CATEGORY.TOTAL,
                display_order=60,
                default_formula="ROUND(SUM(social_this), 2)",
            ),
            _field(
                "net",
                category=CATEGORY.TOTAL,
                display_order=70,
                default_formula="ROUND(gross + deduct_sum, 2)",
            ),
        ),
        parameter_keys=(),
    )


def _salary_inputs() -> dict[str, Decimal]:
    return {
        "base_salary": Decimal("10000.00"),
        "hightemp_subsidy": Decimal("300.00"),
        "weekday_full": Decimal("21.0"),
        "weekday_attended": Decimal("20.0"),
        "phone_allowance": Decimal("100.00"),
        "social_this": Decimal("-500.00"),
    }


def test_topological_order_places_dependencies_first() -> None:
    compiled = compile_formula_set(_salary_catalog(), {})

    order = list(compiled.topological_order)
    assert order.index("base_pay") < order.index("normal_pay")
    assert order.index("normal_pay") < order.index("gross")
    assert order.index("addon_sum") < order.index("gross")
    assert order.index("gross") < order.index("net")
    assert order.index("deduct_sum") < order.index("net")
    assert order == [
        "base_pay",
        "normal_pay",
        "addon_sum",
        "gross",
        "deduct_sum",
        "net",
    ]


def test_topological_order_breaks_ties_by_field_key() -> None:
    catalog = FieldCatalog(
        fields=(
            _field("zeta", display_order=10, default_formula="1"),
            _field("alpha", display_order=10, default_formula="2"),
        )
    )

    assert compile_formula_set(catalog, {}).topological_order == ("alpha", "zeta")


def test_three_node_cycle_reports_the_full_path() -> None:
    catalog = FieldCatalog(
        fields=(
            _field("base_pay", display_order=10, default_formula="0"),
            _field("performance", display_order=30, default_formula="0"),
            _field("overtime_pay_actual", display_order=40, default_formula="0"),
        )
    )
    overrides = {
        "base_pay": "performance + 1",
        "performance": "overtime_pay_actual + 1",
        "overtime_pay_actual": "base_pay + 1",
    }

    with pytest.raises(FormulaError) as raised:
        compile_formula_set(catalog, overrides)

    assert raised.value.code is FormulaErrorCode.CYCLE
    assert raised.value.field_key == "base_pay"
    assert raised.value.path == (
        "base_pay",
        "performance",
        "overtime_pay_actual",
        "base_pay",
    )


def test_self_reference_is_a_cycle() -> None:
    catalog = FieldCatalog(
        fields=(_field("base_pay", display_order=10, default_formula="0"),)
    )

    with pytest.raises(FormulaError) as raised:
        compile_formula_set(catalog, {"base_pay": "base_pay + 1"})

    assert raised.value.code is FormulaErrorCode.CYCLE
    assert raised.value.path == ("base_pay", "base_pay")


def test_category_coverage_warning_lists_uncovered_fields() -> None:
    catalog = FieldCatalog(
        fields=(
            _field(
                "base_pay",
                category=CATEGORY.EARNING,
                display_order=10,
                default_formula="100",
            ),
            _field(
                "bonus",
                category=CATEGORY.EARNING,
                display_order=20,
                default_formula="50",
            ),
            _field(
                "normal_pay",
                category=CATEGORY.TOTAL,
                display_order=30,
                default_formula="ROUND(base_pay, 2)",
            ),
            _field(
                "addon_sum",
                category=CATEGORY.TOTAL,
                display_order=40,
                default_formula="ROUND(0, 2)",
            ),
            _field(
                "deduct_sum",
                category=CATEGORY.TOTAL,
                display_order=50,
                default_formula="ROUND(0, 2)",
            ),
        )
    )

    warnings = category_coverage_warnings(catalog, compile_formula_set(catalog, {}))

    assert len(warnings) == 1
    assert warnings[0].field_key == "normal_pay"
    assert warnings[0].field_keys == ("bonus",)


def test_scheme_evaluation_resolves_sources_and_passes_consistency() -> None:
    evaluation = evaluate_scheme(
        _salary_catalog(), {}, inputs=_salary_inputs(), params={}
    )

    assert evaluation.values == {
        "base_pay": Decimal("9523.81"),
        "hightemp": Decimal("300.00"),
        "normal_pay": Decimal("9823.81"),
        "phone_allowance": Decimal("100.00"),
        "addon_sum": Decimal("100.00"),
        "gross": Decimal("9923.81"),
        "social_this": Decimal("-500.00"),
        "deduct_sum": Decimal("-500.00"),
        "net": Decimal("9423.81"),
    }
    assert evaluation.violations == ()
    assert evaluation.fields["hightemp"].source == "plan"
    assert evaluation.fields["hightemp"].source_key == "hightemp_subsidy"
    assert evaluation.fields["phone_allowance"].source == "import"
    assert evaluation.fields["base_pay"].source == "formula"
    assert evaluation.fields["base_pay"].formula == (
        "ROUND(base_salary / weekday_full * weekday_attended, 2)"
    )


def test_prepared_scheme_evaluates_repeated_scopes_without_recompiling() -> None:
    prepared = prepare_scheme(_salary_catalog(), {})
    inputs = _salary_inputs()

    first = evaluate_prepared(prepared, inputs=inputs, params={})
    second = evaluate_prepared(
        prepared,
        inputs={**inputs, "base_salary": Decimal("20000.00")},
        params={},
    )

    assert first.values["base_pay"] == Decimal("9523.81")
    assert second.values["base_pay"] == Decimal("19047.62")
    assert first.warnings == second.warnings


def test_partial_evaluation_keeps_values_before_the_failing_field() -> None:
    prepared = prepare_scheme(_salary_catalog(), {"net": "1 / 0"})

    evaluation = evaluate_prepared_partial(prepared, inputs=_salary_inputs(), params={})

    assert evaluation.error is not None
    assert evaluation.error.code is FormulaErrorCode.DIVISION_BY_ZERO
    assert evaluation.error.field_key == "net"
    assert evaluation.values["base_pay"] == Decimal("9523.81")
    assert evaluation.values["gross"] == Decimal("9923.81")
    assert "net" not in evaluation.values


def test_fixed_fields_use_the_definition_value_not_inputs() -> None:
    catalog = FieldCatalog(
        fields=(
            _field(
                "meal_allowance",
                category=CATEGORY.ADDON,
                calc_mode=MODE.FIXED,
                display_order=10,
                fixed_value=Decimal("200.00"),
            ),
            _field(
                "addon_sum",
                category=CATEGORY.TOTAL,
                display_order=20,
                default_formula="ROUND(meal_allowance, 2)",
            ),
            _field(
                "normal_pay",
                category=CATEGORY.TOTAL,
                display_order=30,
                default_formula="ROUND(0, 2)",
            ),
            _field(
                "gross",
                category=CATEGORY.TOTAL,
                display_order=40,
                default_formula="ROUND(addon_sum, 2)",
            ),
            _field(
                "deduct_sum",
                category=CATEGORY.TOTAL,
                display_order=50,
                default_formula="ROUND(0, 2)",
            ),
            _field(
                "net",
                category=CATEGORY.TOTAL,
                display_order=60,
                default_formula="ROUND(gross, 2)",
            ),
        )
    )

    evaluation = evaluate_scheme(
        catalog,
        {},
        inputs={"meal_allowance": Decimal("999.00")},
        params={},
    )

    assert evaluation.values["meal_allowance"] == Decimal("200.00")
    assert evaluation.fields["meal_allowance"].source == "fixed"


def test_five_consistency_checks_report_expected_and_actual() -> None:
    catalog = _salary_catalog()
    overrides = {
        "normal_pay": "90",
        "addon_sum": "10",
        "gross": "95",
        "deduct_sum": "-5",
        "net": "95",
    }
    inputs = {
        "base_salary": Decimal("100.00"),
        "hightemp_subsidy": Decimal("0.00"),
        "weekday_full": Decimal("1.0"),
        "weekday_attended": Decimal("1.0"),
        "phone_allowance": Decimal("20.00"),
        "social_this": Decimal("-10.00"),
    }

    evaluation = evaluate_scheme(catalog, overrides, inputs=inputs, params={})

    assert [
        (violation.check, violation.expected, violation.actual)
        for violation in evaluation.violations
    ] == [
        ("normal_pay", Decimal("100.00"), Decimal("90.00")),
        ("addon_sum", Decimal("20.00"), Decimal("10.00")),
        ("gross", Decimal("100.00"), Decimal("95.00")),
        ("deduct_sum", Decimal("-10.00"), Decimal("-5.00")),
        ("net", Decimal("90.00"), Decimal("95.00")),
    ]


def test_consistency_can_be_invoked_directly() -> None:
    catalog = _salary_catalog()
    values = {
        "base_pay": Decimal("100.00"),
        "hightemp": Decimal("0.00"),
        "normal_pay": Decimal("100.00"),
        "phone_allowance": Decimal("20.00"),
        "addon_sum": Decimal("20.00"),
        "gross": Decimal("120.00"),
        "social_this": Decimal("-10.00"),
        "deduct_sum": Decimal("-10.00"),
        "net": Decimal("110.00"),
    }

    assert consistency_violations(catalog, values) == ()


def test_consistency_skips_checks_when_subtotals_are_absent() -> None:
    assert consistency_violations(_salary_catalog(), {}) == ()


def test_consistency_check_results_explain_passing_and_failing_checks() -> None:
    catalog = _salary_catalog()
    values = {
        "base_pay": Decimal("100.00"),
        "hightemp": Decimal("0.00"),
        "normal_pay": Decimal("90.00"),
        "phone_allowance": Decimal("20.00"),
        "addon_sum": Decimal("20.00"),
        "gross": Decimal("120.00"),
        "social_this": Decimal("-10.00"),
        "deduct_sum": Decimal("-10.00"),
        "net": Decimal("110.00"),
    }

    results = consistency_check_results(catalog, values)

    assert [
        (result.check, result.expected, result.actual, result.passed)
        for result in results
    ] == [
        ("normal_pay", Decimal("100.00"), Decimal("90.00"), False),
        ("addon_sum", Decimal("20.00"), Decimal("20.00"), True),
        ("gross", Decimal("110.00"), Decimal("120.00"), False),
        ("deduct_sum", Decimal("-10.00"), Decimal("-10.00"), True),
        ("net", Decimal("110.00"), Decimal("110.00"), True),
    ]
    assert [
        (violation.check, violation.expected, violation.actual)
        for violation in consistency_violations(catalog, values)
    ] == [
        ("normal_pay", Decimal("100.00"), Decimal("90.00")),
        ("gross", Decimal("110.00"), Decimal("120.00")),
    ]


def test_consistency_raises_when_a_category_value_is_missing() -> None:
    catalog = _salary_catalog()
    values = {
        "base_pay": Decimal("100.00"),
        "normal_pay": Decimal("100.00"),
    }

    with pytest.raises(FormulaError) as raised:
        consistency_violations(catalog, values)

    assert raised.value.code is FormulaErrorCode.MISSING_VALUE
    assert raised.value.field_key == "normal_pay"
