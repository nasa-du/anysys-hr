"""Save-time formula primitives used by later configuration slices.

These tests pin the blocking checks (reserved keys, syntax/references/arity,
cycles, limits, monetary scale) and the non-blocking category-coverage
warnings that configuration saves rely on.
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
    field_format,
    is_representable,
)
from app.services.payroll.formula.dependencies import validate_formula_set
from app.services.payroll.formula.validation import (
    validate_field_definition,
    validate_field_key,
    validate_override_keys,
)
from app.services.payroll.formula.version import ENGINE_VERSION, formula_hash

CATEGORY = SalaryFieldCategory
MODE = SalaryFieldCalcMode


def _field(
    field_key: str,
    *,
    category: SalaryFieldCategory = CATEGORY.REFERENCE,
    calc_mode: SalaryFieldCalcMode = MODE.FORMULA,
    default_formula: str | None = "1",
    display_order: int = 10,
) -> FieldMeta:
    return FieldMeta(
        field_key=field_key,
        label=field_key,
        category=category,
        calc_mode=calc_mode,
        default_formula=default_formula,
        display_order=display_order,
    )


def _catalog(*fields: FieldMeta, parameter_keys: tuple[str, ...] = ()) -> FieldCatalog:
    return FieldCatalog(fields=fields, parameter_keys=parameter_keys)


def test_formula_set_reports_every_broken_formula() -> None:
    catalog = _catalog(
        _field("first", default_formula="1 +", display_order=10),
        _field("second", default_formula="missing_field + 1", display_order=20),
    )

    result = validate_formula_set(catalog, {})

    assert result.valid is False
    assert [(error.field_key, error.code) for error in result.errors] == [
        ("first", FormulaErrorCode.SYNTAX_ERROR),
        ("second", FormulaErrorCode.UNKNOWN_FIELD),
    ]
    assert result.topological_order == ()


def test_formula_set_reports_cycles_and_is_invalid() -> None:
    catalog = _catalog(
        _field("a", default_formula="b + 1", display_order=10),
        _field("b", default_formula="a + 1", display_order=20),
    )

    result = validate_formula_set(catalog, {})

    assert result.valid is False
    assert len(result.errors) == 1
    assert result.errors[0].code is FormulaErrorCode.CYCLE
    assert result.errors[0].path == ("a", "b", "a")


def test_formula_set_returns_order_and_coverage_warnings() -> None:
    catalog = _catalog(
        _field("base", category=CATEGORY.EARNING, display_order=10),
        _field("bonus", category=CATEGORY.EARNING, display_order=20),
        _field(
            "normal_pay",
            category=CATEGORY.TOTAL,
            display_order=30,
            default_formula="ROUND(base, 2)",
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

    result = validate_formula_set(catalog, {})

    assert result.valid is True
    assert result.topological_order == (
        "base",
        "bonus",
        "normal_pay",
        "addon_sum",
        "deduct_sum",
    )
    assert [warning.field_key for warning in result.warnings] == ["normal_pay"]
    assert result.warnings[0].field_keys == ("bonus",)


@pytest.mark.parametrize(
    "field_key",
    ["sum", "SUM", "round", "if", "max", "base_salary", "avg_pay_days"],
)
def test_reserved_field_keys_are_rejected(field_key: str) -> None:
    with pytest.raises(FormulaError) as raised:
        validate_field_key(field_key, parameter_keys=("avg_pay_days", "work_hours"))

    assert raised.value.code is FormulaErrorCode.RESERVED_KEY


def test_ordinary_field_key_is_allowed() -> None:
    validate_field_key("seniority_pay", parameter_keys=("avg_pay_days",))


def test_fixed_monetary_value_must_fit_two_decimals() -> None:
    catalog = _catalog(_field("existing"))

    with pytest.raises(FormulaError) as raised:
        validate_field_definition(
            field_key="meal_allowance",
            calc_mode=MODE.FIXED,
            category=CATEGORY.ADDON,
            default_formula=None,
            fixed_value=Decimal("1.005"),
            catalog=catalog,
            parameter_keys=(),
        )

    assert raised.value.code is FormulaErrorCode.VALUE_SCALE


def test_fixed_monetary_value_at_two_decimals_is_allowed() -> None:
    catalog = _catalog(_field("existing"))

    validate_field_definition(
        field_key="meal_allowance",
        calc_mode=MODE.FIXED,
        category=CATEGORY.ADDON,
        default_formula=None,
        fixed_value=Decimal("1.01"),
        catalog=catalog,
        parameter_keys=(),
    )


def test_custom_formula_field_requires_a_formula() -> None:
    catalog = _catalog(_field("existing"))

    with pytest.raises(FormulaError) as raised:
        validate_field_definition(
            field_key="special",
            calc_mode=MODE.FORMULA,
            category=CATEGORY.EARNING,
            default_formula="  ",
            fixed_value=None,
            catalog=catalog,
            parameter_keys=(),
        )

    assert raised.value.code is FormulaErrorCode.SYNTAX_ERROR


def test_custom_formula_field_compiles_against_the_catalog() -> None:
    catalog = _catalog(_field("existing"))

    with pytest.raises(FormulaError) as raised:
        validate_field_definition(
            field_key="special",
            calc_mode=MODE.FORMULA,
            category=CATEGORY.EARNING,
            default_formula="not_a_field + 1",
            fixed_value=None,
            catalog=catalog,
            parameter_keys=(),
        )

    assert raised.value.code is FormulaErrorCode.UNKNOWN_FIELD
    assert raised.value.field_key == "special"


def test_overrides_must_target_existing_formula_fields() -> None:
    catalog = _catalog(
        _field("formula_field"),
        _field("import_field", calc_mode=MODE.IMPORT, default_formula=None),
    )

    with pytest.raises(FormulaError) as unknown:
        validate_override_keys(catalog, {"missing": "1"})
    assert unknown.value.code is FormulaErrorCode.UNKNOWN_FIELD

    with pytest.raises(FormulaError) as not_formula:
        validate_override_keys(catalog, {"import_field": "1"})
    assert not_formula.value.code is FormulaErrorCode.TYPE_ERROR


def test_explicit_empty_override_is_rejected() -> None:
    catalog = _catalog(_field("a"))

    with pytest.raises(FormulaError) as raised:
        compile_formula_set(catalog, {"a": ""})

    assert raised.value.code is FormulaErrorCode.SYNTAX_ERROR
    assert raised.value.field_key == "a"


def test_duplicate_field_keys_are_rejected() -> None:
    with pytest.raises(ValueError, match="duplicate field key"):
        _catalog(_field("a"), _field("a"))


def test_field_formats_are_derived_from_category_and_key() -> None:
    assert field_format("base_pay", CATEGORY.EARNING) == "money"
    assert field_format("weekday_full", CATEGORY.REFERENCE) == "days"
    assert field_format("ot_weekday_hours", CATEGORY.REFERENCE) == "hours"
    assert field_format("custom_flag", CATEGORY.REFERENCE) == "number"


def test_non_monetary_values_allow_four_decimals_only() -> None:
    assert is_representable(Decimal("1.2345"), category=CATEGORY.REFERENCE)
    assert not is_representable(Decimal("1.23456"), category=CATEGORY.REFERENCE)
    assert is_representable(Decimal("1.23"), category=CATEGORY.EARNING)
    assert not is_representable(Decimal("1.234"), category=CATEGORY.EARNING)
    assert not is_representable(Decimal("1E+100"), category=CATEGORY.REFERENCE)


def test_formula_set_collects_every_invalid_override() -> None:
    catalog = _catalog(_field("a"), _field("b"))

    result = validate_formula_set(catalog, {"z_missing": "1", "a_missing": "1"})

    assert result.valid is False
    assert [(error.field_key, error.code) for error in result.errors] == [
        ("a_missing", FormulaErrorCode.UNKNOWN_FIELD),
        ("z_missing", FormulaErrorCode.UNKNOWN_FIELD),
    ]


def test_formula_hash_is_order_independent_and_versioned() -> None:
    first = formula_hash({"b_pay": "1 + 1", "a_pay": "2 + 2"})
    second = formula_hash({"a_pay": "2 + 2", "b_pay": "1 + 1"})

    assert ENGINE_VERSION == "1.0.0"
    assert first == second
    assert first != formula_hash({"a_pay": "2 + 2", "b_pay": "1 + 2"})
    assert len(first) == 64
