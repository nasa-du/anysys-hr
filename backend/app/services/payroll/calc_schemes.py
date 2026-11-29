"""Company-scoped calculation schemes and aggregate formula overrides.

A scheme is a named container of formula overrides only: no amounts and no
workday parameters (spec 4.4, 4.5, 5.3, 5.8, and 12.3.2). Saving the aggregate
PUT replaces the complete override set, validates every effective formula
through the pure engine, and appends one revision with normalized formulas,
``formula_hash``, and ``engine_version``. Value-affecting saves mark eligible
current months whose positions use the scheme ``config_stale``.
"""

import uuid
from typing import Any

from sqlalchemy import ColumnElement, delete, func, or_
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, col, select

from app.core.errors import DomainError
from app.enums import PayrollConfigEntityType
from app.models import (
    CalcScheme,
    CalcSchemeFormula,
    PositionPayrollConfig,
    SalaryFieldDef,
    User,
    get_datetime_utc,
)
from app.schemas_payroll.calc_schemes import (
    CalcSchemeCreate,
    CalcSchemeFormulasPublic,
    CalcSchemeFormulasUpdate,
    CalcSchemeOverridePublic,
    CalcSchemePublic,
    CalcSchemesPublic,
    CalcSchemeUpdate,
    EffectiveFormulaPublic,
)
from app.schemas_payroll.config import ConfigRevisionPublic, ConfigRevisionsPublic
from app.services.common import paginate
from app.services.companies import get_company_or_404
from app.services.payroll import config_staleness, field_catalog, revisions
from app.services.payroll.common import position_blockers
from app.services.payroll.errors import PayrollErrorCode
from app.services.payroll.formula import ENGINE_VERSION, formula_hash
from app.services.payroll.formula.catalog import FieldCatalog
from app.services.payroll.formula.dependencies import (
    FormulaSetValidation,
    validate_formula_set,
)
from app.services.payroll.formula_config import (
    load_scheme_overrides,
    override_rows,
    public_formula_error,
    public_warnings,
)

NOT_FOUND_MESSAGE = "计算方案不存在"
DUPLICATE_CODE_MESSAGE = "计算方案编码已存在"
DEACTIVATE_FIELD_MESSAGE = "仍有岗位引用该计算方案"

ENTITY_TYPE = PayrollConfigEntityType.CALC_SCHEME


def _duplicate_code_error() -> DomainError:
    return DomainError(
        PayrollErrorCode.DUPLICATE_CODE,
        DUPLICATE_CODE_MESSAGE,
        field_errors={"calc_code": DUPLICATE_CODE_MESSAGE},
    )


def _get_scheme_or_404(session: Session, scheme_id: uuid.UUID) -> CalcScheme:
    scheme = session.get(CalcScheme, scheme_id)
    if scheme is None:
        raise DomainError(PayrollErrorCode.NOT_FOUND, NOT_FOUND_MESSAGE)
    return scheme


def _lock_scheme(session: Session, scheme_id: uuid.UUID) -> CalcScheme:
    """Lock the row so concurrent saves serialise their revision numbers."""
    scheme = session.exec(
        select(CalcScheme).where(CalcScheme.id == scheme_id).with_for_update()
    ).first()
    if scheme is None:
        raise DomainError(PayrollErrorCode.NOT_FOUND, NOT_FOUND_MESSAGE)
    return scheme


def _formula_invalid(validation: FormulaSetValidation) -> DomainError:
    return DomainError(
        PayrollErrorCode.FORMULA_INVALID,
        "公式校验未通过",
        formula_errors=[public_formula_error(error) for error in validation.errors],
    )


def _normalized_effective(
    validation: FormulaSetValidation,
) -> dict[str, str]:
    return {
        key: formula.normalized_formula for key, formula in validation.compiled.items()
    }


def _normalized_or_stored(
    validation: FormulaSetValidation, field_key: str, stored_formula: str
) -> str:
    """Return the normalized formula, or the stored text when invalid."""
    compiled = validation.compiled.get(field_key)
    return compiled.normalized_formula if compiled is not None else stored_formula


def _snapshot(
    scheme: CalcScheme,
    *,
    catalog: FieldCatalog,
    rows: list[tuple[CalcSchemeFormula, SalaryFieldDef]],
    validation: FormulaSetValidation,
) -> dict[str, Any]:
    return {
        "company_id": str(scheme.company_id),
        "calc_code": scheme.calc_code,
        "calc_name": scheme.calc_name,
        "note": scheme.note,
        "is_active": scheme.is_active,
        "engine_version": ENGINE_VERSION,
        "formula_hash": formula_hash(_normalized_effective(validation)),
        "default_formulas": {
            field.field_key: field.default_formula or ""
            for field in catalog.formula_fields()
            if field.is_active
        },
        "overrides": [
            {
                "field_key": field.field_key,
                "source_formula": formula.formula_expr,
                "normalized_formula": _normalized_or_stored(
                    validation, field.field_key, formula.formula_expr
                ),
                "note": formula.note,
            }
            for formula, field in rows
        ],
        "effective_formulas": _normalized_effective(validation),
    }


def _override_counts(
    session: Session, scheme_ids: list[uuid.UUID]
) -> dict[uuid.UUID, int]:
    if not scheme_ids:
        return {}
    rows = session.exec(
        select(
            col(CalcSchemeFormula.calc_scheme_id),
            func.count(),
        )
        .where(col(CalcSchemeFormula.calc_scheme_id).in_(scheme_ids))
        .group_by(col(CalcSchemeFormula.calc_scheme_id))
    ).all()
    return dict(rows)


def _position_counts(
    session: Session, scheme_ids: list[uuid.UUID]
) -> dict[uuid.UUID, int]:
    if not scheme_ids:
        return {}
    rows = session.exec(
        select(
            col(PositionPayrollConfig.calc_scheme_id),
            func.count(),
        )
        .where(col(PositionPayrollConfig.calc_scheme_id).in_(scheme_ids))
        .group_by(col(PositionPayrollConfig.calc_scheme_id))
    ).all()
    return dict(rows)


def _public_many(session: Session, schemes: list[CalcScheme]) -> list[CalcSchemePublic]:
    if not schemes:
        return []
    scheme_ids = [scheme.id for scheme in schemes]
    revision_numbers = revisions.latest_revision_numbers(
        session, entity_type=ENTITY_TYPE, entity_ids=scheme_ids
    )
    override_counts = _override_counts(session, scheme_ids)
    position_counts = _position_counts(session, scheme_ids)

    result: list[CalcSchemePublic] = []
    for scheme in schemes:
        result.append(
            CalcSchemePublic(
                id=scheme.id,
                company_id=scheme.company_id,
                calc_code=scheme.calc_code,
                calc_name=scheme.calc_name,
                is_active=scheme.is_active,
                note=scheme.note,
                created_at=scheme.created_at,
                updated_at=scheme.updated_at,
                revision_no=revision_numbers.get(scheme.id, 0),
                override_count=override_counts.get(scheme.id, 0),
                position_count=position_counts.get(scheme.id, 0),
            )
        )
    return result


def _public_one(session: Session, scheme: CalcScheme) -> CalcSchemePublic:
    return _public_many(session, [scheme])[0]


def _validation_for(
    session: Session, scheme: CalcScheme
) -> tuple[FieldCatalog, dict[str, str], FormulaSetValidation]:
    catalog, _ = field_catalog.load_catalog(session)
    overrides = load_scheme_overrides(session, [scheme.id]).get(scheme.id, {})
    validation = validate_formula_set(catalog, overrides, active_only=True)
    return catalog, overrides, validation


def _public_formulas(session: Session, scheme: CalcScheme) -> CalcSchemeFormulasPublic:
    catalog, overrides, validation = _validation_for(session, scheme)
    rows = override_rows(session, scheme.id)

    overrides_public = [
        CalcSchemeOverridePublic(
            field_key=field.field_key,
            label=field.label,
            formula=(
                _normalized_or_stored(validation, field.field_key, formula.formula_expr)
            ),
            note=formula.note,
        )
        for formula, field in rows
    ]

    effective: list[EffectiveFormulaPublic] = []
    for field in catalog.formula_fields():
        if not field.is_active:
            continue
        text = overrides.get(field.field_key, field.default_formula)
        compiled = validation.compiled.get(field.field_key)
        effective.append(
            EffectiveFormulaPublic(
                field_key=field.field_key,
                label=field.label,
                source=("override" if field.field_key in overrides else "default"),
                formula=text,
                normalized_formula=(
                    compiled.normalized_formula if compiled is not None else None
                ),
                dependencies=(
                    list(compiled.dependencies) if compiled is not None else []
                ),
                parameters=(list(compiled.parameters) if compiled is not None else []),
            )
        )

    revision_no = revisions.current_revision_no(
        session, entity_type=ENTITY_TYPE, entity_id=scheme.id
    )
    return CalcSchemeFormulasPublic(
        scheme_id=scheme.id,
        revision_no=revision_no,
        engine_version=ENGINE_VERSION,
        formula_hash=formula_hash(_normalized_effective(validation)),
        valid=validation.valid,
        overrides=overrides_public,
        effective_formulas=effective,
        topological_order=list(validation.topological_order),
        formula_errors=[public_formula_error(error) for error in validation.errors],
        warnings=public_warnings(validation.warnings),
    )


def list_calc_schemes(
    session: Session,
    *,
    company_id: uuid.UUID,
    keyword: str | None,
    is_active: bool | None,
    skip: int,
    limit: int,
) -> CalcSchemesPublic:
    """List one company's schemes ordered by business code."""
    get_company_or_404(session, company_id)
    statement = select(CalcScheme)
    count_statement = select(func.count()).select_from(CalcScheme)

    filters: list[ColumnElement[bool]] = [col(CalcScheme.company_id) == company_id]
    normalized_keyword = keyword.strip() if keyword else ""
    if normalized_keyword:
        pattern = f"%{normalized_keyword}%"
        filters.append(
            or_(
                col(CalcScheme.calc_code).ilike(pattern),
                col(CalcScheme.calc_name).ilike(pattern),
            )
        )
    if is_active is not None:
        filters.append(col(CalcScheme.is_active) == is_active)
    statement = statement.where(*filters)
    count_statement = count_statement.where(*filters)

    statement = statement.order_by(col(CalcScheme.calc_code).asc())
    items, count = paginate(session, statement, count_statement, skip=skip, limit=limit)
    return CalcSchemesPublic(data=_public_many(session, items), count=count)


def get_calc_scheme(session: Session, scheme_id: uuid.UUID) -> CalcSchemePublic:
    """Return one scheme with revision, override, and position counts."""
    return _public_one(session, _get_scheme_or_404(session, scheme_id))


def create_calc_scheme(
    session: Session,
    payload: CalcSchemeCreate,
    *,
    actor: User,
) -> CalcSchemePublic:
    """Create the scheme and revision 1 with no overrides."""
    get_company_or_404(session, payload.company_id)
    existing = session.exec(
        select(CalcScheme.id).where(
            CalcScheme.company_id == payload.company_id,
            CalcScheme.calc_code == payload.calc_code,
        )
    ).first()
    if existing is not None:
        raise _duplicate_code_error()

    catalog, _ = field_catalog.load_catalog(session)
    validation = validate_formula_set(catalog, {}, active_only=True)
    if validation.errors:
        raise _formula_invalid(validation)

    scheme = CalcScheme(
        company_id=payload.company_id,
        calc_code=payload.calc_code,
        calc_name=payload.calc_name,
        is_active=payload.is_active,
        note=payload.note,
    )
    session.add(scheme)
    try:
        revisions.append_revision(
            session,
            entity_type=ENTITY_TYPE,
            entity_id=scheme.id,
            snapshot=_snapshot(scheme, catalog=catalog, rows=[], validation=validation),
            change_note=None,
            actor=actor,
        )
        session.commit()
    except IntegrityError:
        session.rollback()
        raise _duplicate_code_error()
    session.refresh(scheme)
    return _public_one(session, scheme)


def update_calc_scheme(
    session: Session,
    scheme_id: uuid.UUID,
    payload: CalcSchemeUpdate,
    *,
    actor: User,
) -> CalcSchemePublic:
    """Apply metadata changes and append a revision guarded by the caller's."""
    scheme = _lock_scheme(session, scheme_id)
    revision_no = revisions.current_revision_no(
        session, entity_type=ENTITY_TYPE, entity_id=scheme.id
    )
    if payload.base_revision_no != revision_no:
        raise revisions.revision_conflict_error()

    changes = payload.change_fields()
    if not changes:
        session.commit()
        return _public_one(session, scheme)

    if changes.get("is_active") is False and scheme.is_active:
        count, blockers = position_blockers(
            session,
            PositionPayrollConfig.calc_scheme_id == scheme.id,
        )
        if count:
            raise DomainError(
                PayrollErrorCode.DEACTIVATE_BLOCKED,
                f"无法停用：仍有 {count} 个岗位引用该计算方案",
                field_errors={"is_active": DEACTIVATE_FIELD_MESSAGE},
                blockers=blockers,
                blocker_count=count,
            )

    catalog, _, validation = _validation_for(session, scheme)
    if changes.get("is_active") is True and not scheme.is_active and validation.errors:
        raise _formula_invalid(validation)

    active_changed = "is_active" in changes and changes["is_active"] != scheme.is_active
    for field, value in changes.items():
        setattr(scheme, field, value)
    scheme.updated_at = get_datetime_utc()
    session.add(scheme)

    rows = override_rows(session, scheme.id)
    revisions.append_revision(
        session,
        entity_type=ENTITY_TYPE,
        entity_id=scheme.id,
        snapshot=_snapshot(scheme, catalog=catalog, rows=rows, validation=validation),
        change_note=payload.change_note,
        actor=actor,
    )
    if active_changed:
        config_staleness.mark_calc_scheme_months_stale(
            session,
            company_id=scheme.company_id,
            calc_scheme_id=scheme.id,
        )
    session.commit()
    session.refresh(scheme)
    return _public_one(session, scheme)


def get_calc_scheme_formulas(
    session: Session, scheme_id: uuid.UUID
) -> CalcSchemeFormulasPublic:
    """Return overrides plus the effective formula set with dependencies."""
    return _public_formulas(session, _get_scheme_or_404(session, scheme_id))


def replace_calc_scheme_formulas(
    session: Session,
    scheme_id: uuid.UUID,
    payload: CalcSchemeFormulasUpdate,
    *,
    actor: User,
) -> CalcSchemeFormulasPublic:
    """Replace the complete override set atomically with engine validation."""
    scheme = _lock_scheme(session, scheme_id)
    revision_no = revisions.current_revision_no(
        session, entity_type=ENTITY_TYPE, entity_id=scheme.id
    )
    if payload.base_revision_no != revision_no:
        raise revisions.revision_conflict_error()

    catalog, _ = field_catalog.load_catalog(session)
    requested = {item.field_key: item.formula for item in payload.formulas}
    validation = validate_formula_set(catalog, requested, active_only=True)
    if validation.errors:
        raise _formula_invalid(validation)

    _, _, previous_validation = _validation_for(session, scheme)
    value_changed = _normalized_effective(validation) != _normalized_effective(
        previous_validation
    )

    field_ids = {
        row.field_key: row.id
        for row in field_catalog.load_field_rows(session)
        if row.field_key in requested
    }
    session.exec(
        delete(CalcSchemeFormula).where(
            col(CalcSchemeFormula.calc_scheme_id) == scheme.id
        )
    )
    notes = {item.field_key: item.note for item in payload.formulas}
    for field_key in validation.compiled:
        if field_key not in requested:
            continue
        session.add(
            CalcSchemeFormula(
                calc_scheme_id=scheme.id,
                field_def_id=field_ids[field_key],
                formula_expr=requested[field_key],
                note=notes.get(field_key),
            )
        )
    session.flush()

    rows = override_rows(session, scheme.id)
    revisions.append_revision(
        session,
        entity_type=ENTITY_TYPE,
        entity_id=scheme.id,
        snapshot=_snapshot(scheme, catalog=catalog, rows=rows, validation=validation),
        change_note=payload.change_note,
        actor=actor,
    )
    if value_changed:
        config_staleness.mark_calc_scheme_months_stale(
            session,
            company_id=scheme.company_id,
            calc_scheme_id=scheme.id,
        )
    session.commit()
    session.refresh(scheme)
    return _public_formulas(session, scheme)


def list_calc_scheme_revisions(
    session: Session, scheme_id: uuid.UUID, *, skip: int, limit: int
) -> ConfigRevisionsPublic:
    """List one scheme's revisions newest first."""
    _get_scheme_or_404(session, scheme_id)
    return revisions.list_revisions(
        session,
        entity_type=ENTITY_TYPE,
        entity_id=scheme_id,
        skip=skip,
        limit=limit,
    )


def get_calc_scheme_revision(
    session: Session, scheme_id: uuid.UUID, revision_id: uuid.UUID
) -> ConfigRevisionPublic:
    """Return one revision, scoped to its scheme."""
    _get_scheme_or_404(session, scheme_id)
    return revisions.get_revision_or_404(
        session,
        entity_type=ENTITY_TYPE,
        entity_id=scheme_id,
        revision_id=revision_id,
    )
