"""Pure payroll formula engine.

The package is a pure-function boundary: it imports no SQLAlchemy, FastAPI, or
database code, and it executes only the whitelisted AST node types.
"""

from app.services.payroll.errors import FormulaErrorCode
from app.services.payroll.formula.catalog import (
    COMPOSITION_INPUT_KEYS,
    FUNCTIONS,
    WORKDAY_PARAMETER_KEYS,
    FieldCatalog,
    FieldMeta,
    field_format,
)
from app.services.payroll.formula.dependencies import (
    CompiledFormulaSet,
    ConsistencyCheckResult,
    ConsistencyViolation,
    FormulaSetValidation,
    category_coverage_warnings,
    compile_formula_set,
    consistency_check_results,
    consistency_violations,
    validate_formula_set,
)
from app.services.payroll.formula.errors import FormulaError
from app.services.payroll.formula.evaluator import evaluate
from app.services.payroll.formula.scheme import (
    PreparedScheme,
    SchemeEvaluation,
    SchemeFieldResult,
    evaluate_prepared,
    evaluate_prepared_partial,
    evaluate_scheme,
    prepare_scheme,
)
from app.services.payroll.formula.validation import (
    CompiledFormula,
    CoverageWarning,
    check_value_scale,
    compile_formula,
    is_representable,
    normalize_formula,
    validate_field_definition,
    validate_field_key,
    validate_override_keys,
)
from app.services.payroll.formula.version import ENGINE_VERSION, formula_hash

__all__ = [
    "COMPOSITION_INPUT_KEYS",
    "ENGINE_VERSION",
    "FUNCTIONS",
    "WORKDAY_PARAMETER_KEYS",
    "CompiledFormula",
    "CompiledFormulaSet",
    "ConsistencyCheckResult",
    "ConsistencyViolation",
    "CoverageWarning",
    "FieldCatalog",
    "FieldMeta",
    "FormulaError",
    "FormulaErrorCode",
    "FormulaSetValidation",
    "PreparedScheme",
    "SchemeEvaluation",
    "SchemeFieldResult",
    "category_coverage_warnings",
    "check_value_scale",
    "compile_formula",
    "compile_formula_set",
    "consistency_check_results",
    "consistency_violations",
    "evaluate",
    "evaluate_prepared",
    "evaluate_prepared_partial",
    "evaluate_scheme",
    "field_format",
    "formula_hash",
    "is_representable",
    "normalize_formula",
    "prepare_scheme",
    "validate_field_definition",
    "validate_field_key",
    "validate_formula_set",
    "validate_override_keys",
]
