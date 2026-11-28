"""Evaluate a complete field catalog for one employee-like scope.

Resolves ``plan``/``import``/``fixed`` sources, evaluates formula fields in the
deterministic topological order, checks monetary scale, and runs the five
consistency checks. Missing source values stay missing and fail only when a
formula actually references them.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal

from app.enums import SalaryFieldCalcMode, SalaryFieldCategory
from app.services.payroll.formula.catalog import FieldCatalog, FieldMeta
from app.services.payroll.formula.dependencies import (
    CompiledFormulaSet,
    ConsistencyViolation,
    category_coverage_warnings,
    compile_formula_set,
    consistency_violations,
)
from app.services.payroll.formula.errors import FormulaError
from app.services.payroll.formula.evaluator import evaluate
from app.services.payroll.formula.validation import CoverageWarning, check_value_scale


@dataclass(frozen=True, slots=True)
class PreparedScheme:
    """A compiled field graph reusable across employees in one run."""

    catalog: FieldCatalog
    compiled: CompiledFormulaSet
    warnings: tuple[CoverageWarning, ...]


@dataclass(frozen=True, slots=True)
class SchemeFieldResult:
    field_key: str
    label: str
    category: SalaryFieldCategory
    calc_mode: SalaryFieldCalcMode
    source: str
    source_key: str | None
    formula: str | None
    value: Decimal | None


@dataclass(frozen=True, slots=True)
class SchemeEvaluation:
    values: Mapping[str, Decimal]
    fields: Mapping[str, SchemeFieldResult]
    violations: tuple[ConsistencyViolation, ...]
    warnings: tuple[CoverageWarning, ...]
    error: FormulaError | None = None


def _resolve_source(
    field_source_key: str | None, inputs: Mapping[str, Decimal]
) -> Decimal | None:
    if field_source_key is None:
        return None
    return inputs.get(field_source_key)


def prepare_scheme(
    catalog: FieldCatalog, overrides: Mapping[str, str]
) -> PreparedScheme:
    """Compile and order a field graph once for repeated evaluation."""
    compiled = compile_formula_set(catalog, overrides, active_only=True)
    return PreparedScheme(
        catalog=catalog,
        compiled=compiled,
        warnings=category_coverage_warnings(catalog, compiled),
    )


def evaluate_scheme(
    catalog: FieldCatalog,
    overrides: Mapping[str, str],
    *,
    inputs: Mapping[str, Decimal],
    params: Mapping[str, Decimal],
) -> SchemeEvaluation:
    """Prepare and evaluate a complete field graph for one scope."""
    return evaluate_prepared(
        prepare_scheme(catalog, overrides), inputs=inputs, params=params
    )


def _field_result(
    field: FieldMeta, *, formula: str | None, value: Decimal | None
) -> SchemeFieldResult:
    return SchemeFieldResult(
        field_key=field.field_key,
        label=field.label,
        category=field.category,
        calc_mode=field.calc_mode,
        source=field.calc_mode.value,
        source_key=field.source_key,
        formula=formula,
        value=value,
    )


def evaluate_prepared(
    prepared: PreparedScheme,
    *,
    inputs: Mapping[str, Decimal],
    params: Mapping[str, Decimal],
) -> SchemeEvaluation:
    """Evaluate every active field once, raising on the first formula error."""
    return _evaluate_prepared(
        prepared, inputs=inputs, params=params, raise_on_error=True
    )


def evaluate_prepared_partial(
    prepared: PreparedScheme,
    *,
    inputs: Mapping[str, Decimal],
    params: Mapping[str, Decimal],
) -> SchemeEvaluation:
    """Evaluate as far as possible, returning the error and partial values."""
    return _evaluate_prepared(
        prepared, inputs=inputs, params=params, raise_on_error=False
    )


def _field_values(
    results: Mapping[str, SchemeFieldResult],
) -> dict[str, Decimal]:
    return {
        field_key: result.value
        for field_key, result in results.items()
        if result.value is not None
    }


def _evaluate_prepared(
    prepared: PreparedScheme,
    *,
    inputs: Mapping[str, Decimal],
    params: Mapping[str, Decimal],
    raise_on_error: bool,
) -> SchemeEvaluation:
    """Shared evaluation loop for strict and partial consumers."""
    catalog = prepared.catalog
    compiled_set = prepared.compiled

    scope: dict[str, Decimal] = dict(inputs)
    results: dict[str, SchemeFieldResult] = {}

    try:
        for field in catalog.fields:
            if not field.is_active or field.calc_mode is SalaryFieldCalcMode.FORMULA:
                continue
            if field.calc_mode is SalaryFieldCalcMode.FIXED:
                value = field.fixed_value
            else:
                value = _resolve_source(field.source_key, inputs)
            if value is not None:
                scope[field.field_key] = value
            results[field.field_key] = _field_result(field, formula=None, value=value)

        for field_key in compiled_set.topological_order:
            field = catalog.fields_by_key[field_key]
            formula = compiled_set.formulas[field_key]
            value = evaluate(
                formula.ast, values=scope, params=params, field_key=field_key
            )
            check_value_scale(value, field=field, field_key=field_key)
            scope[field_key] = value
            results[field_key] = _field_result(
                field, formula=formula.normalized_formula, value=value
            )

        violations = consistency_violations(catalog, _field_values(results))
    except FormulaError as error:
        if raise_on_error:
            raise
        return SchemeEvaluation(
            values=_field_values(results),
            fields=results,
            violations=(),
            warnings=prepared.warnings,
            error=error,
        )

    return SchemeEvaluation(
        values=_field_values(results),
        fields=results,
        violations=violations,
        warnings=prepared.warnings,
    )
