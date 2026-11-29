"""Effective-formula loading and validation for calculation schemes.

Field-definition saves and scheme saves both validate the enabled schemes'
effective formulas. The helpers here load the overrides once, use the pure
engine's ``validate_formula_set``, and expose the identifiers a broken formula
still references so deactivation guards stay conservative.
"""

import re
import uuid
from collections.abc import Iterable
from dataclasses import dataclass

from sqlmodel import Session, col, select

from app.enums import SalaryFieldCalcMode
from app.models import CalcScheme, CalcSchemeFormula, SalaryFieldDef
from app.schemas_payroll.common import FormulaErrorPublic
from app.schemas_payroll.formulas import FormulaWarningPublic
from app.services.payroll.errors import FormulaErrorCode
from app.services.payroll.formula.catalog import (
    FUNCTION_NAMES,
    FieldCatalog,
    FieldMeta,
)
from app.services.payroll.formula.dependencies import (
    FormulaSetValidation,
    validate_formula_set,
)
from app.services.payroll.formula.errors import FormulaError
from app.services.payroll.formula.validation import (
    CoverageWarning,
    compile_formula,
)

_IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_FUNCTION_NAMES = frozenset(name.lower() for name in FUNCTION_NAMES)


def public_formula_error(
    error: FormulaError, scheme: CalcScheme | None = None
) -> FormulaErrorPublic:
    """Serialize a formula detail error; add scheme context when known."""
    params = dict(error.params)
    if scheme is not None:
        params.setdefault("calc_code", scheme.calc_code)
        params.setdefault("calc_name", scheme.calc_name)
    return FormulaErrorPublic(
        code=error.code.value,
        message=error.message,
        field_key=error.field_key,
        position=error.position,
        params=params or None,
    )


def public_warnings(
    warnings: Iterable[CoverageWarning],
) -> list[FormulaWarningPublic]:
    """Serialize and de-duplicate category coverage warnings."""
    unique: dict[tuple[str, str | None, tuple[str, ...]], CoverageWarning] = {}
    for warning in warnings:
        unique[(warning.code, warning.field_key, warning.field_keys)] = warning
    return [
        FormulaWarningPublic(
            code=warning.code,
            message=warning.message,
            field_key=warning.field_key,
            field_keys=list(warning.field_keys),
        )
        for warning in unique.values()
    ]


@dataclass(frozen=True, slots=True)
class SchemeFormulaState:
    """One scheme and its effective-formula validation result."""

    scheme: CalcScheme
    overrides: dict[str, str]
    validation: FormulaSetValidation


def load_enabled_schemes(session: Session) -> list[CalcScheme]:
    """Return every enabled scheme ordered by company and code."""
    return list(
        session.exec(
            select(CalcScheme)
            .where(CalcScheme.is_active)
            .order_by(col(CalcScheme.company_id), col(CalcScheme.calc_code))
        ).all()
    )


def load_scheme_overrides(
    session: Session, scheme_ids: list[uuid.UUID]
) -> dict[uuid.UUID, dict[str, str]]:
    """Return each scheme's override map keyed by field key."""
    if not scheme_ids:
        return {}
    rows = session.exec(
        select(CalcSchemeFormula, SalaryFieldDef)
        .join(
            SalaryFieldDef,
            col(CalcSchemeFormula.field_def_id) == col(SalaryFieldDef.id),
        )
        .where(col(CalcSchemeFormula.calc_scheme_id).in_(scheme_ids))
    ).all()
    overrides: dict[uuid.UUID, dict[str, str]] = {}
    for formula, field in rows:
        overrides.setdefault(formula.calc_scheme_id, {})[field.field_key] = (
            formula.formula_expr
        )
    return overrides


def override_rows(
    session: Session, scheme_id: uuid.UUID
) -> list[tuple[CalcSchemeFormula, SalaryFieldDef]]:
    """Return a scheme's override rows joined to their field definitions."""
    return list(
        session.exec(
            select(CalcSchemeFormula, SalaryFieldDef)
            .join(
                SalaryFieldDef,
                col(CalcSchemeFormula.field_def_id) == col(SalaryFieldDef.id),
            )
            .where(CalcSchemeFormula.calc_scheme_id == scheme_id)
            .order_by(col(SalaryFieldDef.display_order), col(SalaryFieldDef.field_key))
        ).all()
    )


def validate_catalog_against_schemes(
    session: Session, catalog: FieldCatalog
) -> tuple[list[tuple[CalcScheme | None, FormulaError]], list[CoverageWarning]]:
    """Validate every enabled scheme's effective formulas.

    With no enabled scheme, the catalog's own default set is validated so a
    custom default formula is still checked for syntax, references, cycles,
    and limits. Returns blocking errors paired with their scheme and the
    non-blocking category coverage warnings.
    """
    schemes = load_enabled_schemes(session)
    if not schemes:
        result = validate_formula_set(catalog, {}, active_only=True)
        # An empty system-field default is allowed when no scheme uses it
        # (spec 4.9: empty only if every scheme that uses the field overrides).
        filtered = [
            error
            for error in result.errors
            if not _allowed_empty_system_default(catalog, error)
        ]
        return [(None, error) for error in filtered], list(result.warnings)

    overrides_by_scheme = load_scheme_overrides(
        session, [scheme.id for scheme in schemes]
    )
    errors: list[tuple[CalcScheme | None, FormulaError]] = []
    warnings: list[CoverageWarning] = []
    for scheme in schemes:
        result = validate_formula_set(
            catalog, overrides_by_scheme.get(scheme.id, {}), active_only=True
        )
        errors.extend((scheme, error) for error in result.errors)
        warnings.extend(result.warnings)
    return errors, warnings


def _allowed_empty_system_default(catalog: FieldCatalog, error: FormulaError) -> bool:
    if error.code is not FormulaErrorCode.SYNTAX_ERROR or error.field_key is None:
        return False
    field = catalog.fields_by_key.get(error.field_key)
    return (
        field is not None
        and field.is_system
        and field.calc_mode is SalaryFieldCalcMode.FORMULA
        and not (field.default_formula or "").strip()
    )


def formula_references_field(
    text: str, *, field_key: str, field: FieldMeta, catalog: FieldCatalog
) -> bool:
    """Whether one formula references ``field_key``, even when it is broken."""
    try:
        compiled = compile_formula(text, field_key=field.field_key, catalog=catalog)
    except FormulaError:
        return field_key in _identifiers(text)
    return field_key in compiled.dependencies


def _identifiers(text: str) -> set[str]:
    return {
        match.group(0)
        for match in _IDENTIFIER.finditer(text)
        if match.group(0).lower() not in _FUNCTION_NAMES
    }


def schemes_referencing_field(
    session: Session, catalog: FieldCatalog, *, field_key: str
) -> list[CalcScheme]:
    """Return enabled schemes whose effective formulas reference a field."""
    schemes = load_enabled_schemes(session)
    overrides_by_scheme = load_scheme_overrides(
        session, [scheme.id for scheme in schemes]
    )
    referencing: list[CalcScheme] = []
    for scheme in schemes:
        overrides = overrides_by_scheme.get(scheme.id, {})
        for field in catalog.formula_fields():
            if not field.is_active:
                continue
            text = overrides.get(field.field_key, field.default_formula)
            if text is None:
                continue
            if formula_references_field(
                text, field_key=field_key, field=field, catalog=catalog
            ):
                referencing.append(scheme)
                break
    return referencing
