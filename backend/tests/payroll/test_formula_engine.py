"""Pure formula engine behaviour at its public expression seam.

These tests exercise the production tokenizer/parser/evaluator through
``compile_formula`` + ``evaluate`` only; no database or FastAPI is involved.
Expected values are worked examples from the payroll spec section 6 and the
golden-case fixtures.
"""

from decimal import Decimal

import pytest

from app.enums import SalaryFieldCalcMode, SalaryFieldCategory
from app.services.payroll.errors import FormulaErrorCode
from app.services.payroll.formula import (
    FieldCatalog,
    FieldMeta,
    FormulaError,
    compile_formula,
    evaluate,
    normalize_formula,
)
from app.services.payroll.formula.ast import (
    BinaryOp,
    Comparison,
    FunctionCall,
    Number,
)
from app.services.payroll.formula.catalog import MAX_TOKENS

PARAMETER_KEYS = ("avg_pay_days", "work_hours", "ot_mult_weekday")


def _catalog(
    *,
    fields: tuple[FieldMeta, ...] = (),
    parameter_keys: tuple[str, ...] = PARAMETER_KEYS,
) -> FieldCatalog:
    return FieldCatalog(
        fields=(
            FieldMeta(
                field_key="result",
                label="结果",
                category=SalaryFieldCategory.REFERENCE,
                calc_mode=SalaryFieldCalcMode.FORMULA,
                display_order=10,
            ),
            *fields,
        ),
        parameter_keys=parameter_keys,
    )


def _evaluate(
    expression: str,
    *,
    values: dict[str, Decimal] | None = None,
    params: dict[str, Decimal] | None = None,
    catalog: FieldCatalog | None = None,
    field_key: str = "result",
    step_limit: int = 20_000,
) -> Decimal:
    compiled = compile_formula(
        expression, field_key=field_key, catalog=catalog or _catalog()
    )
    return evaluate(
        compiled.ast,
        values=values or {},
        params=params or {},
        field_key=field_key,
        step_limit=step_limit,
    )


@pytest.mark.parametrize(
    ("expression", "expected"),
    [
        ("1 + 2 * 3", "7"),
        ("(1 + 2) * 3", "9"),
        ("10 / 4", "2.5"),
        ("2 - 3 - 4", "-5"),
        ("1--2", "3"),
        ("-2.5 + 1", "-1.5"),
        ("+7", "7"),
        ("1 / 3 * 3", "0.9999999999999999999999999999"),
    ],
)
def test_arithmetic_follows_decimal_rules(expression: str, expected: str) -> None:
    assert _evaluate(expression) == Decimal(expected)


@pytest.mark.parametrize(
    ("expression", "expected"),
    [
        ("ROUND(1.005, 2)", "1.01"),
        ("ROUND(2.345, 2)", "2.35"),
        ("ROUND(-2.5, 0)", "-3"),
        ("ROUND(1250, -2)", "1300"),
        ("ROUND(0.005 + 0.005, 2)", "0.01"),
        ("round(1.005, 2)", "1.01"),
    ],
)
def test_round_uses_half_up(expression: str, expected: str) -> None:
    assert _evaluate(expression) == Decimal(expected)


@pytest.mark.parametrize(
    ("expression", "expected"),
    [
        ("IF(1 = 1, 10, 1 / 0)", "10"),
        ("IF(1 <> 2, 5, 1 / 0)", "5"),
        ("IF(1 == 1, 7, 0)", "7"),
        ("IF(1 != 2, 8, 0)", "8"),
        ("IF(2, 9, 0)", "9"),
        ("IF(0, 9, 0)", "0"),
        ("IF(2 > 1, 1, 0)", "1"),
        ("IF(2 <= 1, 1, 0)", "0"),
        ("IF(1 < 2, 1, 0)", "1"),
        ("IF(2 >= 2, 1, 0)", "1"),
        ("1 = 1", "1"),
        ("1 <> 1", "0"),
    ],
)
def test_comparisons_and_lazy_if(expression: str, expected: str) -> None:
    assert _evaluate(expression) == Decimal(expected)


@pytest.mark.parametrize(
    ("expression", "expected"),
    [
        ("SUM(1, 2, 3)", "6"),
        ("SUM(1)", "1"),
        ("MIN(3, 1, 2)", "1"),
        ("MAX(3, 1, 2)", "3"),
        ("ABS(-4.5)", "4.5"),
    ],
)
def test_aggregate_functions(expression: str, expected: str) -> None:
    assert _evaluate(expression) == Decimal(expected)


def test_field_and_parameter_references_resolve_exactly() -> None:
    catalog = _catalog(
        fields=(
            FieldMeta(
                field_key="base_pay",
                label="基本工资(实)",
                category=SalaryFieldCategory.EARNING,
                calc_mode=SalaryFieldCalcMode.FORMULA,
                display_order=20,
            ),
        )
    )

    result = _evaluate(
        "base_pay + {ot_mult_weekday} * {work_hours}",
        values={"base_pay": Decimal("100.00")},
        params={"ot_mult_weekday": Decimal("1.5"), "work_hours": Decimal("8")},
        catalog=catalog,
    )

    assert result == Decimal("112.0")


def test_normalize_strips_equals_and_aliases() -> None:
    assert normalize_formula("=ROUND(1, 2)") == "ROUND(1, 2)"
    assert normalize_formula("  a == b  ") == "a = b"
    assert normalize_formula("a != b") == "a <> b"
    assert normalize_formula("a <= b") == "a <= b"


@pytest.mark.parametrize(
    ("expression", "code"),
    [
        ("", FormulaErrorCode.SYNTAX_ERROR),
        ("1 < 2 < 3", FormulaErrorCode.SYNTAX_ERROR),
        ("1 2", FormulaErrorCode.SYNTAX_ERROR),
        ("()", FormulaErrorCode.SYNTAX_ERROR),
        ("a.b", FormulaErrorCode.SYNTAX_ERROR),
        ("a[0]", FormulaErrorCode.SYNTAX_ERROR),
        ("[1, 2]", FormulaErrorCode.SYNTAX_ERROR),
        ("1;2", FormulaErrorCode.SYNTAX_ERROR),
        ("1 if 1 else 2", FormulaErrorCode.SYNTAX_ERROR),
        ("'text'", FormulaErrorCode.SYNTAX_ERROR),
        ("not_a_field + 1", FormulaErrorCode.UNKNOWN_FIELD),
        ("{not_a_param} + 1", FormulaErrorCode.UNKNOWN_PARAMETER),
        ("FOO(1)", FormulaErrorCode.UNKNOWN_FUNCTION),
        ("ROUND(1)", FormulaErrorCode.ARITY_ERROR),
        ("SUM()", FormulaErrorCode.ARITY_ERROR),
        ("ABS(1, 2)", FormulaErrorCode.ARITY_ERROR),
        ("IF(1, 2)", FormulaErrorCode.ARITY_ERROR),
        ("ROUND(1, 1.5)", FormulaErrorCode.SYNTAX_ERROR),
        ("ROUND(1, 11)", FormulaErrorCode.LIMIT_EXCEEDED),
    ],
)
def test_compile_reports_stable_error_codes(
    expression: str, code: FormulaErrorCode
) -> None:
    with pytest.raises(FormulaError) as raised:
        compile_formula(expression, field_key="result", catalog=_catalog())

    assert raised.value.code is code
    assert raised.value.field_key == "result"
    assert raised.value.message


def test_division_by_zero_fails_at_evaluation_time() -> None:
    with pytest.raises(FormulaError) as raised:
        _evaluate("1 / 0")

    assert raised.value.code is FormulaErrorCode.DIVISION_BY_ZERO
    assert raised.value.position == 2


def test_missing_value_is_reported_for_the_evaluated_field() -> None:
    catalog = _catalog(
        fields=(
            FieldMeta(
                field_key="base_pay",
                label="基本工资(实)",
                category=SalaryFieldCategory.EARNING,
                calc_mode=SalaryFieldCalcMode.FORMULA,
                display_order=20,
            ),
        )
    )

    with pytest.raises(FormulaError) as raised:
        _evaluate("base_pay + 1", field_key="result", catalog=catalog)

    assert raised.value.code is FormulaErrorCode.MISSING_VALUE
    assert raised.value.field_key == "result"


def test_evaluation_step_budget_is_enforced() -> None:
    with pytest.raises(FormulaError) as raised:
        _evaluate("1 + 2 + 3", step_limit=2)

    assert raised.value.code is FormulaErrorCode.LIMIT_EXCEEDED


def test_field_references_are_case_sensitive() -> None:
    catalog = _catalog(
        fields=(
            FieldMeta(
                field_key="base_pay",
                label="基本工资(实)",
                category=SalaryFieldCategory.EARNING,
                calc_mode=SalaryFieldCalcMode.FORMULA,
                display_order=20,
            ),
        )
    )

    with pytest.raises(FormulaError) as raised:
        compile_formula("BASE_PAY + 1", field_key="result", catalog=catalog)

    assert raised.value.code is FormulaErrorCode.UNKNOWN_FIELD


def test_inactive_field_reference_is_rejected() -> None:
    catalog = _catalog(
        fields=(
            FieldMeta(
                field_key="old_bonus",
                label="停用补贴",
                category=SalaryFieldCategory.EARNING,
                calc_mode=SalaryFieldCalcMode.IMPORT,
                is_active=False,
            ),
        )
    )

    with pytest.raises(FormulaError) as raised:
        compile_formula("old_bonus + 1", field_key="result", catalog=catalog)

    assert raised.value.code is FormulaErrorCode.INACTIVE_FIELD
    assert raised.value.position == 0


def test_missing_right_parenthesis_is_a_syntax_error() -> None:
    with pytest.raises(FormulaError) as raised:
        compile_formula("(1 + 2", field_key="result", catalog=_catalog())

    assert raised.value.code is FormulaErrorCode.SYNTAX_ERROR


def test_malformed_parameter_reference_is_a_syntax_error() -> None:
    with pytest.raises(FormulaError) as raised:
        compile_formula("{avg_pay_days", field_key="result", catalog=_catalog())

    assert raised.value.code is FormulaErrorCode.SYNTAX_ERROR


def test_token_count_limit_is_enforced_independently_of_length() -> None:
    expression = "1+" * (MAX_TOKENS // 2) + "1"

    with pytest.raises(FormulaError) as raised:
        compile_formula(expression, field_key="result", catalog=_catalog())

    assert raised.value.code is FormulaErrorCode.LIMIT_EXCEEDED
    assert len(expression) < 2_000


def test_round_accepts_a_unary_plus_digit_literal() -> None:
    assert _evaluate("ROUND(1.005, +2)") == Decimal("1.01")


def test_defensive_whitelist_rejects_unknown_nodes_and_operators() -> None:
    with pytest.raises(FormulaError) as unknown_node:
        evaluate(
            object(),  # type: ignore[arg-type]
            values={},
            params={},
            field_key="result",
        )
    assert unknown_node.value.code is FormulaErrorCode.TYPE_ERROR

    with pytest.raises(FormulaError) as unknown_operator:
        evaluate(
            BinaryOp("^", Number(Decimal(1), 0, "1"), Number(Decimal(2), 0, "2"), 0),
            values={},
            params={},
            field_key="result",
        )
    assert unknown_operator.value.code is FormulaErrorCode.TYPE_ERROR

    assert evaluate(
        Comparison("?", Number(Decimal(1), 0, "1"), Number(Decimal(2), 0, "2"), 0),
        values={},
        params={},
        field_key="result",
    ) == Decimal(0)

    with pytest.raises(FormulaError) as unknown_function:
        evaluate(
            FunctionCall("foo", (), 0),
            values={},
            params={},
            field_key="result",
        )
    assert unknown_function.value.code is FormulaErrorCode.UNKNOWN_FUNCTION


def test_defensive_round_and_division_guards() -> None:
    with pytest.raises(FormulaError) as division:
        evaluate(
            BinaryOp("/", Number(Decimal(1), 0, "1"), Number(Decimal(0), 2, "0"), 1),
            values={},
            params={},
            field_key="result",
        )
    assert division.value.code is FormulaErrorCode.DIVISION_BY_ZERO
    assert division.value.position == 1

    with pytest.raises(FormulaError) as non_literal_digits:
        evaluate(
            FunctionCall(
                "round",
                (
                    Number(Decimal(1), 0, "1"),
                    BinaryOp(
                        "+", Number(Decimal(1), 0, "1"), Number(Decimal(1), 0, "1"), 3
                    ),
                ),
                0,
            ),
            values={},
            params={},
            field_key="result",
        )
    assert non_literal_digits.value.code is FormulaErrorCode.SYNTAX_ERROR


def test_overflow_becomes_value_range() -> None:
    big = "9" * 30
    expression = " * ".join([big] * 4)

    with pytest.raises(FormulaError) as raised:
        _evaluate(expression)

    assert raised.value.code is FormulaErrorCode.VALUE_RANGE


def test_underflow_becomes_value_range() -> None:
    big = "9" * 30
    expression = "1 / " + " / ".join([big] * 5)

    with pytest.raises(FormulaError) as raised:
        _evaluate(expression)

    assert raised.value.code is FormulaErrorCode.VALUE_RANGE


def test_out_of_exponent_range_literal_is_rejected() -> None:
    with pytest.raises(FormulaError) as raised:
        evaluate(
            Number(Decimal("1E-101"), 0, "1E-101"),
            values={},
            params={},
            field_key="result",
        )

    assert raised.value.code is FormulaErrorCode.VALUE_RANGE


def test_round_quantize_overflow_becomes_value_range() -> None:
    with pytest.raises(FormulaError) as raised:
        evaluate(
            FunctionCall(
                "round",
                (Number(Decimal("1E+100"), 0, "1E+100"), Number(Decimal(2), 8, "2")),
                0,
            ),
            values={},
            params={},
            field_key="result",
        )

    assert raised.value.code is FormulaErrorCode.VALUE_RANGE
