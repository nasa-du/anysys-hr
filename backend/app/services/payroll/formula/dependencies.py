"""Field dependency graph, deterministic order, cycles, and consistency.

Everything here is pure and operates on compiled formulas plus resolved field
values. The graph contains only formula fields; ``plan``/``import``/``fixed``
fields are leaves.
"""

import heapq
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import ROUND_HALF_UP, Decimal

from app.enums import SalaryFieldCategory
from app.services.payroll.errors import FormulaErrorCode
from app.services.payroll.formula.catalog import FieldCatalog
from app.services.payroll.formula.errors import FormulaError
from app.services.payroll.formula.validation import (
    MONEY_QUANTUM,
    SUBTOTAL_CHECKS,
    CompiledFormula,
    CoverageWarning,
    compile_formula,
    validate_override_keys,
)

SUBTOTAL_CATEGORIES = dict(SUBTOTAL_CHECKS)


@dataclass(frozen=True, slots=True)
class CompiledFormulaSet:
    formulas: Mapping[str, CompiledFormula]
    topological_order: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class FormulaSetValidation:
    compiled: Mapping[str, CompiledFormula]
    topological_order: tuple[str, ...]
    errors: tuple[FormulaError, ...]
    warnings: tuple[CoverageWarning, ...]

    @property
    def valid(self) -> bool:
        return not self.errors


@dataclass(frozen=True, slots=True)
class ConsistencyViolation:
    check: str
    expected: Decimal
    actual: Decimal


@dataclass(frozen=True, slots=True)
class ConsistencyCheckResult:
    """One category-anchored check, including the passing ones.

    The payroll detail drawer explains every number, so it needs the expected
    and actual values even when the check passed. Calculation only consumes
    the violations.
    """

    check: str
    expected: Decimal
    actual: Decimal
    passed: bool


def _order_key(catalog: FieldCatalog, field_key: str) -> tuple[int, str]:
    field = catalog.fields_by_key[field_key]
    return (field.display_order, field.field_key)


def _reference_order_key(catalog: FieldCatalog, field_key: str) -> tuple[int, int, str]:
    field = catalog.fields_by_key.get(field_key)
    if field is None:
        return (1, 0, field_key)
    return (0, field.display_order, field.field_key)


def compile_formula_set(
    catalog: FieldCatalog,
    overrides: Mapping[str, str],
    *,
    active_only: bool = True,
) -> CompiledFormulaSet:
    """Compile every effective formula, detect cycles, and order the graph."""
    validation = validate_formula_set(catalog, overrides, active_only=active_only)
    if validation.errors:
        raise validation.errors[0]
    return CompiledFormulaSet(
        formulas=validation.compiled,
        topological_order=validation.topological_order,
    )


def validate_formula_set(
    catalog: FieldCatalog,
    overrides: Mapping[str, str],
    *,
    active_only: bool = True,
) -> FormulaSetValidation:
    """Collect blocking errors for every effective formula in the set."""
    errors: list[FormulaError] = []
    for field_key in sorted(
        overrides, key=lambda key: _reference_order_key(catalog, key)
    ):
        try:
            validate_override_keys(catalog, {field_key: overrides[field_key]})
        except FormulaError as error:
            errors.append(error)

    compiled: dict[str, CompiledFormula] = {}
    for field in catalog.formula_fields():
        if active_only and not field.is_active:
            continue
        text = (
            overrides[field.field_key]
            if field.field_key in overrides
            else field.default_formula
        )
        if text is None or not text.strip():
            errors.append(
                FormulaError(
                    FormulaErrorCode.SYNTAX_ERROR,
                    field_key=field.field_key,
                    message=f"字段 {field.field_key} 没有可用公式",
                )
            )
            continue
        try:
            compiled[field.field_key] = compile_formula(
                text, field_key=field.field_key, catalog=catalog
            )
        except FormulaError as error:
            errors.append(error)

    order: tuple[str, ...] = ()
    warnings: tuple[CoverageWarning, ...] = ()
    if not errors:
        try:
            order = topological_order(catalog, compiled)
        except FormulaError as error:
            errors.append(error)
    if not errors:
        warnings = category_coverage_warnings(
            catalog, CompiledFormulaSet(formulas=compiled, topological_order=order)
        )
    return FormulaSetValidation(
        compiled=compiled,
        topological_order=order,
        errors=tuple(errors),
        warnings=warnings,
    )


def detect_cycles(
    catalog: FieldCatalog, compiled: Mapping[str, CompiledFormula]
) -> None:
    """Raise ``formula_cycle`` with the full path at the first DFS cycle."""
    state: dict[str, int] = {}
    stack: list[str] = []

    def visit(field_key: str) -> None:
        state[field_key] = 1
        stack.append(field_key)
        for dependency in compiled[field_key].dependencies:
            if dependency not in compiled:
                continue
            if state.get(dependency) == 1:
                start = stack.index(dependency)
                path = (*stack[start:], dependency)
                raise FormulaError(FormulaErrorCode.CYCLE, field_key=path[0], path=path)
            if state.get(dependency, 0) == 0:
                visit(dependency)
        stack.pop()
        state[field_key] = 2

    for field_key in sorted(compiled, key=lambda key: _order_key(catalog, key)):
        if state.get(field_key, 0) == 0:
            visit(field_key)


def topological_order(
    catalog: FieldCatalog, compiled: Mapping[str, CompiledFormula]
) -> tuple[str, ...]:
    """Deterministic Kahn order, stable by display order then field key."""
    detect_cycles(catalog, compiled)

    indegree = dict.fromkeys(compiled, 0)
    dependents: dict[str, list[str]] = {field_key: [] for field_key in compiled}
    for field_key, formula in compiled.items():
        for dependency in formula.dependencies:
            if dependency in compiled:
                indegree[field_key] += 1
                dependents[dependency].append(field_key)

    ready = [
        (_order_key(catalog, field_key), field_key)
        for field_key, count in indegree.items()
        if count == 0
    ]
    heapq.heapify(ready)
    order: list[str] = []
    while ready:
        _, field_key = heapq.heappop(ready)
        order.append(field_key)
        for dependent in dependents[field_key]:
            indegree[dependent] -= 1
            if indegree[dependent] == 0:
                heapq.heappush(ready, (_order_key(catalog, dependent), dependent))
    return tuple(order)


def category_coverage_warnings(
    catalog: FieldCatalog, compiled: CompiledFormulaSet
) -> tuple[CoverageWarning, ...]:
    """List active category fields missing from their subtotal formula."""
    warnings: list[CoverageWarning] = []
    for check_key, category in SUBTOTAL_CHECKS:
        formula = compiled.formulas.get(check_key)
        if formula is None:
            continue
        covered = set(formula.dependencies)
        missing = [
            field.field_key
            for field in catalog.fields
            if field.is_active
            and field.category is category
            and field.field_key not in covered
        ]
        if missing:
            labels = "、".join(
                catalog.fields_by_key[field_key].label for field_key in missing
            )
            warnings.append(
                CoverageWarning(
                    code="category_coverage_missing",
                    message=f"合计公式 {check_key} 未包含类别字段：{labels}",
                    field_key=check_key,
                    field_keys=tuple(missing),
                )
            )
    return tuple(warnings)


def _money(value: Decimal) -> Decimal:
    return value.quantize(MONEY_QUANTUM, rounding=ROUND_HALF_UP)


def _category_sum(
    catalog: FieldCatalog,
    values: Mapping[str, Decimal],
    *,
    category: SalaryFieldCategory,
    check_key: str,
) -> Decimal:
    total = Decimal(0)
    for field in catalog.fields:
        if not field.is_active or field.category is not category:
            continue
        value = values.get(field.field_key)
        if value is None:
            raise FormulaError(
                FormulaErrorCode.MISSING_VALUE,
                field_key=check_key,
                params={"reference": field.field_key},
            )
        total += value
    return _money(total)


def consistency_check_results(
    catalog: FieldCatalog, values: Mapping[str, Decimal]
) -> tuple[ConsistencyCheckResult, ...]:
    """Run the five category-anchored checks in their fixed order."""
    results: list[ConsistencyCheckResult] = []

    def check(check_key: str, expected: Decimal) -> None:
        actual = values.get(check_key)
        if actual is None:
            return
        results.append(
            ConsistencyCheckResult(
                check=check_key,
                expected=expected,
                actual=actual,
                passed=actual == expected,
            )
        )

    def check_subtotal(check_key: str) -> None:
        if check_key not in values:
            return
        check(
            check_key,
            _category_sum(
                catalog,
                values,
                category=SUBTOTAL_CATEGORIES[check_key],
                check_key=check_key,
            ),
        )

    check_subtotal("normal_pay")
    check_subtotal("addon_sum")
    normal_pay = values.get("normal_pay")
    addon_sum = values.get("addon_sum")
    if "gross" in values and normal_pay is not None and addon_sum is not None:
        check("gross", _money(normal_pay + addon_sum))
    check_subtotal("deduct_sum")
    gross = values.get("gross")
    deduct_sum = values.get("deduct_sum")
    if "net" in values and gross is not None and deduct_sum is not None:
        check("net", _money(gross + deduct_sum))
    return tuple(results)


def consistency_violations(
    catalog: FieldCatalog, values: Mapping[str, Decimal]
) -> tuple[ConsistencyViolation, ...]:
    """Return only the failing checks; calculation fails on any entry."""
    return tuple(
        ConsistencyViolation(
            check=result.check, expected=result.expected, actual=_money(result.actual)
        )
        for result in consistency_check_results(catalog, values)
        if not result.passed
    )
