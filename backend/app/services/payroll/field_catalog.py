"""Database-backed field catalog loading shared by payroll configuration.

The pure engine's ``FieldCatalog`` is built from rows here. Formula endpoints,
field-definition saves, and calculation-scheme saves must all see the same
vocabulary: every field definition (including inactive ones) plus the active
numeric global parameters and the workday parameter keys.
"""

from collections.abc import Iterable

from sqlmodel import Session, col, select

from app.enums import PayrollGlobalParamType
from app.models import PayrollGlobalParam, SalaryFieldDef
from app.services.payroll.formula.catalog import (
    WORKDAY_PARAMETER_KEYS,
    FieldCatalog,
    FieldMeta,
)


def load_field_rows(session: Session) -> list[SalaryFieldDef]:
    """Return every field definition in the single global display order."""
    return list(
        session.exec(
            select(SalaryFieldDef).order_by(
                col(SalaryFieldDef.display_order), col(SalaryFieldDef.field_key)
            )
        ).all()
    )


def field_meta(row: SalaryFieldDef) -> FieldMeta:
    """Convert one definition row to the engine's immutable metadata."""
    return FieldMeta(
        field_key=row.field_key,
        label=row.label,
        category=row.category,
        calc_mode=row.calc_mode,
        source_key=row.source_key,
        default_formula=row.default_formula,
        fixed_value=row.fixed_value,
        display_order=row.display_order,
        visible=row.visible,
        is_system=row.is_system,
        is_active=row.is_active,
    )


def load_numeric_global_params(session: Session) -> list[PayrollGlobalParam]:
    """Return active numeric global parameters available as ``{key}``."""
    return list(
        session.exec(
            select(PayrollGlobalParam)
            .where(
                PayrollGlobalParam.is_active,
                PayrollGlobalParam.value_type == PayrollGlobalParamType.NUMBER,
            )
            .order_by(
                col(PayrollGlobalParam.display_order), col(PayrollGlobalParam.key)
            )
        ).all()
    )


def load_parameter_keys(session: Session) -> frozenset[str]:
    """Return the parameter keys a formula may reference."""
    return frozenset(WORKDAY_PARAMETER_KEYS) | {
        param.key for param in load_numeric_global_params(session)
    }


def load_reserved_parameter_keys(session: Session) -> frozenset[str]:
    """Return every parameter key, active or not.

    Field keys may never collide with any parameter key, including a
    deactivated numeric parameter that could be reactivated later and JSON
    parameters that formulas cannot reference.
    """
    global_keys = session.exec(select(PayrollGlobalParam.key)).all()
    return frozenset(WORKDAY_PARAMETER_KEYS) | set(global_keys)


def load_catalog(session: Session) -> tuple[FieldCatalog, list[PayrollGlobalParam]]:
    """Return the field catalog and the active numeric global parameters."""
    rows = load_field_rows(session)
    numeric_globals = load_numeric_global_params(session)
    parameter_keys = set(WORKDAY_PARAMETER_KEYS) | {
        param.key for param in numeric_globals
    }
    catalog = FieldCatalog(
        fields=(field_meta(row) for row in rows),
        parameter_keys=parameter_keys,
    )
    return catalog, numeric_globals


def catalog_with_field(catalog: FieldCatalog, field: FieldMeta) -> FieldCatalog:
    """Return a catalog where ``field`` replaces or adds one definition."""
    fields: Iterable[FieldMeta] = (
        field if existing.field_key == field.field_key else existing
        for existing in catalog.fields
    )
    by_key = {existing.field_key for existing in catalog.fields}
    merged = list(fields)
    if field.field_key not in by_key:
        merged.append(field)
    return FieldCatalog(fields=merged, parameter_keys=catalog.parameter_keys)
