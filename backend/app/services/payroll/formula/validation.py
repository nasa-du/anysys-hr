"""Compilation and save-time validation helpers.

The parser understands syntax; this module resolves names against the run
catalog, normalizes stored text, extracts dependencies, and provides the
primitives later configuration slices use at save time. It raises
``FormulaError`` and never touches the database.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from functools import lru_cache

from app.enums import SalaryFieldCalcMode, SalaryFieldCategory
from app.services.payroll.errors import FormulaErrorCode
from app.services.payroll.formula.ast import Expression
from app.services.payroll.formula.catalog import (
    COMPOSITION_INPUT_KEYS,
    MONETARY_CATEGORIES,
    FieldCatalog,
    FieldMeta,
    is_reserved_key,
)
from app.services.payroll.formula.errors import FormulaError
from app.services.payroll.formula.parser import ParsedFormula, parse
from app.services.payroll.formula.tokenizer import tokenize
from app.services.payroll.formula.version import ENGINE_VERSION

MONEY_QUANTUM = Decimal("0.01")
NON_MONEY_QUANTUM = Decimal("0.0001")

SUBTOTAL_CHECKS: tuple[tuple[str, SalaryFieldCategory], ...] = (
    ("normal_pay", SalaryFieldCategory.EARNING),
    ("addon_sum", SalaryFieldCategory.ADDON),
    ("deduct_sum", SalaryFieldCategory.DEDUCTION),
)


@dataclass(frozen=True, slots=True)
class CompiledFormula:
    field_key: str
    source_formula: str
    normalized_formula: str
    ast: Expression
    dependencies: tuple[str, ...]
    parameters: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class CoverageWarning:
    code: str
    message: str
    field_key: str | None = None
    field_keys: tuple[str, ...] = ()


def normalize_formula(expression: str) -> str:
    """Strip one optional leading ``=`` and normalize comparison aliases."""
    text = expression.strip()
    if text.startswith("=") and not text.startswith("=="):
        text = text[1:].lstrip()
    return text.replace("!=", "<>").replace("==", "=")


@lru_cache(maxsize=4_096)
def _parse_cached(
    normalized_formula: str, field_key: str, engine_version: str
) -> ParsedFormula:
    """Parse once per (field, normalized text, engine version) tuple."""
    del engine_version  # part of the cache key, not of parsing
    return parse(tokenize(normalized_formula, field_key=field_key), field_key=field_key)


def compile_formula(
    expression: str, *, field_key: str, catalog: FieldCatalog
) -> CompiledFormula:
    """Normalize, tokenize, parse, and resolve one formula."""
    normalized = normalize_formula(expression)
    parsed = _parse_cached(normalized, field_key, ENGINE_VERSION)

    dependencies: list[str] = []
    for field_reference in parsed.field_refs:
        meta = catalog.fields_by_key.get(field_reference.name)
        if meta is not None:
            if not meta.is_active:
                raise FormulaError(
                    FormulaErrorCode.INACTIVE_FIELD,
                    field_key=field_key,
                    position=field_reference.position,
                    message=f"公式引用了已停用字段 {field_reference.name}",
                    params={"reference": field_reference.name},
                )
        elif field_reference.name not in COMPOSITION_INPUT_KEYS:
            raise FormulaError(
                FormulaErrorCode.UNKNOWN_FIELD,
                field_key=field_key,
                position=field_reference.position,
                message=f"未知字段 {field_reference.name}",
                params={"reference": field_reference.name},
            )
        if field_reference.name not in dependencies:
            dependencies.append(field_reference.name)

    parameters: list[str] = []
    for parameter_reference in parsed.parameter_refs:
        if parameter_reference.name not in catalog.parameter_keys:
            raise FormulaError(
                FormulaErrorCode.UNKNOWN_PARAMETER,
                field_key=field_key,
                position=parameter_reference.position,
                message=f"未知参数 {parameter_reference.name}",
                params={"reference": parameter_reference.name},
            )
        if parameter_reference.name not in parameters:
            parameters.append(parameter_reference.name)

    return CompiledFormula(
        field_key=field_key,
        source_formula=expression,
        normalized_formula=normalized,
        ast=parsed.ast,
        dependencies=tuple(dependencies),
        parameters=tuple(parameters),
    )


def validate_override_keys(catalog: FieldCatalog, overrides: Mapping[str, str]) -> None:
    """Only existing formula fields may be overridden by a scheme."""
    for field_key in overrides:
        field = catalog.fields_by_key.get(field_key)
        if field is None:
            raise FormulaError(
                FormulaErrorCode.UNKNOWN_FIELD,
                field_key=field_key,
                message=f"未知字段 {field_key}",
                params={"reference": field_key},
            )
        if field.calc_mode is not SalaryFieldCalcMode.FORMULA:
            raise FormulaError(
                FormulaErrorCode.TYPE_ERROR,
                field_key=field_key,
                message=f"只有公式字段可以覆盖，{field_key} 不是公式字段",
            )
        if not field.is_active:
            raise FormulaError(
                FormulaErrorCode.INACTIVE_FIELD,
                field_key=field_key,
                message=f"字段 {field.label} 已停用，不能保存覆盖",
            )


def is_representable(value: Decimal, *, category: SalaryFieldCategory) -> bool:
    """Whether a value exactly fits its field's declared scale."""
    quantum = MONEY_QUANTUM if category in MONETARY_CATEGORIES else NON_MONEY_QUANTUM
    try:
        return value == value.quantize(quantum)
    except InvalidOperation:
        return False


def check_value_scale(value: Decimal, *, field: FieldMeta, field_key: str) -> None:
    """Reject values that do not exactly fit the field's stored scale."""
    if is_representable(value, category=field.category):
        return
    raise FormulaError(
        FormulaErrorCode.VALUE_SCALE,
        field_key=field_key,
        message=(
            f"字段 {field.label} 的结果必须精确表示为 "
            f"{2 if field.is_money else 4} 位小数"
        ),
    )


def validate_field_key(field_key: str, *, parameter_keys: tuple[str, ...]) -> None:
    """Reject a field key that collides with a function, input, or parameter."""
    if is_reserved_key(field_key, parameter_keys=parameter_keys):
        raise FormulaError(
            FormulaErrorCode.RESERVED_KEY,
            field_key=field_key,
            message=f"字段键 {field_key} 与保留字冲突",
            params={"reference": field_key},
        )


def validate_field_definition(
    *,
    field_key: str,
    calc_mode: SalaryFieldCalcMode,
    category: SalaryFieldCategory,
    default_formula: str | None,
    fixed_value: Decimal | None,
    catalog: FieldCatalog,
    parameter_keys: tuple[str, ...],
) -> None:
    """Save-time checks for creating or editing a field definition.

    Raises ``FormulaError`` for blocking problems (reserved key, invalid
    formula, fixed-value scale).
    """
    validate_field_key(field_key, parameter_keys=parameter_keys)

    if calc_mode is SalaryFieldCalcMode.FIXED and fixed_value is not None:
        if not is_representable(fixed_value, category=category):
            raise FormulaError(
                FormulaErrorCode.VALUE_SCALE,
                field_key=field_key,
                message="固定金额必须精确表示为 2 位小数",
            )

    if calc_mode is SalaryFieldCalcMode.FORMULA:
        if default_formula is None or not default_formula.strip():
            raise FormulaError(
                FormulaErrorCode.SYNTAX_ERROR,
                field_key=field_key,
                message="自定义公式字段必须提供非空默认公式",
            )
        compile_formula(default_formula, field_key=field_key, catalog=catalog)
