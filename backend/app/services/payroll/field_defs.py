"""System-wide salary field definitions (spec 4.9, 5.7, and 12.3.5).

The 32 system fields are seeded at startup and can only be hidden, never
deactivated or deleted. Custom fields are formula, import, or fixed; their
identity columns are immutable and every save appends a full revision. The
derived display ``format`` comes from the field category and key, not a column.
"""

import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy import ColumnElement, func, or_
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, col, select

from app.core.errors import Blocker, DomainError
from app.enums import (
    PayrollConfigEntityType,
    SalaryFieldCalcMode,
    SalaryFieldCategory,
)
from app.models import CalcScheme, SalaryFieldDef, User, get_datetime_utc
from app.schemas_payroll.common import compact_decimal
from app.schemas_payroll.config import ConfigRevisionPublic, ConfigRevisionsPublic
from app.schemas_payroll.field_defs import (
    CUSTOM_CALC_MODES,
    FieldDefCreate,
    FieldDefPublic,
    FieldDefsPublic,
    FieldDefUpdate,
)
from app.schemas_payroll.formulas import FormulaWarningPublic
from app.services.common import PAYROLL_MAX_BLOCKERS, paginate
from app.services.payroll import config_staleness, field_catalog, revisions
from app.services.payroll.defaults import SYSTEM_DEFAULT_FORMULAS
from app.services.payroll.errors import PayrollErrorCode
from app.services.payroll.formula.catalog import (
    FieldCatalog,
    FieldMeta,
    field_format,
    is_reserved_key,
)
from app.services.payroll.formula.errors import FormulaError
from app.services.payroll.formula.validation import (
    compile_formula,
    is_representable,
    normalize_formula,
)
from app.services.payroll.formula_config import (
    public_formula_error,
    public_warnings,
    schemes_referencing_field,
    validate_catalog_against_schemes,
)

NOT_FOUND_MESSAGE = "字段定义不存在"
DUPLICATE_KEY_MESSAGE = "字段键已存在"
DUPLICATE_LABEL_MESSAGE = "字段名已存在"
RESERVED_KEY_MESSAGE = "字段键与保留字冲突"

ENTITY_TYPE = PayrollConfigEntityType.SALARY_FIELD_DEF


def _invalid(field: str, message: str) -> DomainError:
    return DomainError(
        PayrollErrorCode.INVALID_FIELD_DEF,
        message,
        field_errors={field: message},
    )


def _formula_invalid(
    errors: list[tuple[CalcScheme | None, FormulaError]],
) -> DomainError:
    return DomainError(
        PayrollErrorCode.FORMULA_INVALID,
        "字段默认公式未通过校验",
        formula_errors=[
            public_formula_error(error, scheme) for scheme, error in errors
        ],
    )


def _fixed_value_text(
    value: Decimal | None, *, field_key: str, category: SalaryFieldCategory
) -> str | None:
    if value is None:
        return None
    if field_format(field_key, category) == "money":
        return str(value.quantize(Decimal("0.01")))
    return compact_decimal(value)


def _snapshot(row: SalaryFieldDef) -> dict[str, Any]:
    """Return the complete definition snapshot stored on every revision."""
    return {
        "field_key": row.field_key,
        "label": row.label,
        "category": row.category.value,
        "calc_mode": row.calc_mode.value,
        "source_key": row.source_key,
        "fixed_value": _fixed_value_text(
            row.fixed_value, field_key=row.field_key, category=row.category
        ),
        "default_formula": row.default_formula,
        "display_order": row.display_order,
        "visible": row.visible,
        "is_system": row.is_system,
        "is_active": row.is_active,
        "note": row.note,
    }


def _get_field_or_404(session: Session, field_def_id: uuid.UUID) -> SalaryFieldDef:
    field = session.get(SalaryFieldDef, field_def_id)
    if field is None:
        raise DomainError(PayrollErrorCode.NOT_FOUND, NOT_FOUND_MESSAGE)
    return field


def _public(row: SalaryFieldDef, *, revision_no: int) -> FieldDefPublic:
    return FieldDefPublic(
        id=row.id,
        field_key=row.field_key,
        label=row.label,
        category=row.category,
        calc_mode=row.calc_mode,
        source_key=row.source_key,
        fixed_value=_fixed_value_text(
            row.fixed_value, field_key=row.field_key, category=row.category
        ),
        default_formula=row.default_formula,
        system_default_formula=(
            SYSTEM_DEFAULT_FORMULAS.get(row.field_key) if row.is_system else None
        ),
        display_order=row.display_order,
        visible=row.visible,
        is_system=row.is_system,
        is_active=row.is_active,
        note=row.note,
        format=field_format(row.field_key, row.category),
        created_at=row.created_at,
        updated_at=row.updated_at,
        revision_no=revision_no,
    )


def _public_many(session: Session, rows: list[SalaryFieldDef]) -> list[FieldDefPublic]:
    revision_numbers = revisions.latest_revision_numbers(
        session, entity_type=ENTITY_TYPE, entity_ids=[row.id for row in rows]
    )
    return [_public(row, revision_no=revision_numbers.get(row.id, 0)) for row in rows]


def list_field_defs(
    session: Session,
    *,
    category: SalaryFieldCategory | None,
    calc_mode: SalaryFieldCalcMode | None,
    is_active: bool | None,
    visible: bool | None,
    keyword: str | None,
    skip: int,
    limit: int,
) -> FieldDefsPublic:
    """List definitions in the single global display order."""
    statement = select(SalaryFieldDef)
    count_statement = select(func.count()).select_from(SalaryFieldDef)

    filters: list[ColumnElement[bool]] = []
    if category is not None:
        filters.append(col(SalaryFieldDef.category) == category)
    if calc_mode is not None:
        filters.append(col(SalaryFieldDef.calc_mode) == calc_mode)
    if is_active is not None:
        filters.append(col(SalaryFieldDef.is_active) == is_active)
    if visible is not None:
        filters.append(col(SalaryFieldDef.visible) == visible)
    normalized_keyword = keyword.strip() if keyword else ""
    if normalized_keyword:
        pattern = f"%{normalized_keyword}%"
        filters.append(
            or_(
                col(SalaryFieldDef.field_key).ilike(pattern),
                col(SalaryFieldDef.label).ilike(pattern),
            )
        )
    statement = statement.where(*filters)
    count_statement = count_statement.where(*filters)

    statement = statement.order_by(
        col(SalaryFieldDef.display_order).asc(),
        col(SalaryFieldDef.field_key).asc(),
    )
    items, count = paginate(session, statement, count_statement, skip=skip, limit=limit)
    return FieldDefsPublic(data=_public_many(session, items), count=count)


def get_field_def(session: Session, field_def_id: uuid.UUID) -> FieldDefPublic:
    """Return one definition with its derived format and revision number."""
    return _public_many(session, [_get_field_or_404(session, field_def_id)])[0]


def _next_display_order(session: Session) -> int:
    """Append custom fields after the current largest display order."""
    max_order = session.exec(select(func.max(SalaryFieldDef.display_order))).one()
    return (max_order or 0) + 10


def _validate_identity(
    session: Session, *, field_key: str, label: str, parameter_keys: frozenset[str]
) -> None:
    if is_reserved_key(field_key, parameter_keys=parameter_keys):
        raise _invalid("field_key", RESERVED_KEY_MESSAGE)
    existing_key = session.exec(
        select(SalaryFieldDef.id).where(SalaryFieldDef.field_key == field_key)
    ).first()
    if existing_key is not None:
        raise _invalid("field_key", DUPLICATE_KEY_MESSAGE)
    existing_label = session.exec(
        select(SalaryFieldDef.id).where(SalaryFieldDef.label == label)
    ).first()
    if existing_label is not None:
        raise _invalid("label", DUPLICATE_LABEL_MESSAGE)


def _validate_create_shape(payload: FieldDefCreate) -> None:
    if payload.calc_mode not in CUSTOM_CALC_MODES:
        raise _invalid("calc_mode", "自定义字段仅支持公式、导入或固定金额")
    if payload.calc_mode is SalaryFieldCalcMode.FORMULA:
        if payload.fixed_value is not None:
            raise _invalid("fixed_value", "只有固定金额字段可以设置金额")
        if payload.default_formula is None or not payload.default_formula.strip():
            raise _invalid("default_formula", "自定义公式字段必须提供非空默认公式")
    else:
        if payload.default_formula is not None and payload.default_formula.strip():
            raise _invalid("default_formula", "只有公式字段可以设置默认公式")
        if payload.calc_mode is SalaryFieldCalcMode.FIXED:
            if payload.fixed_value is None:
                raise _invalid("fixed_value", "固定金额字段必须提供金额")
        elif payload.fixed_value is not None:
            raise _invalid("fixed_value", "只有固定金额字段可以设置金额")
    if payload.fixed_value is not None and not is_representable(
        payload.fixed_value, category=payload.category
    ):
        raise _invalid(
            "fixed_value", "固定值必须符合字段精度（金额 2 位、其他最多 4 位小数）"
        )


def _prospective_meta(
    payload: FieldDefCreate,
    *,
    label: str,
    default_formula: str | None,
    display_order: int,
) -> FieldMeta:
    return FieldMeta(
        field_key=payload.field_key,
        label=label,
        category=payload.category,
        calc_mode=payload.calc_mode,
        source_key=(
            payload.field_key
            if payload.calc_mode is SalaryFieldCalcMode.IMPORT
            else None
        ),
        default_formula=default_formula,
        fixed_value=payload.fixed_value,
        display_order=display_order,
        visible=payload.visible,
        is_system=False,
        is_active=True,
    )


def create_field_def(
    session: Session,
    payload: FieldDefCreate,
    *,
    actor: User,
) -> FieldDefPublic:
    """Create a custom field, validate the formula graph, and append revision 1."""
    label = payload.label.strip()
    if not label:
        raise _invalid("label", "字段名不能为空")
    parameter_keys = field_catalog.load_reserved_parameter_keys(session)
    _validate_identity(
        session,
        field_key=payload.field_key,
        label=label,
        parameter_keys=parameter_keys,
    )
    _validate_create_shape(payload)

    default_formula = payload.default_formula
    if default_formula is not None:
        default_formula = normalize_formula(default_formula) or None
    display_order = (
        payload.display_order
        if payload.display_order is not None
        else _next_display_order(session)
    )

    catalog, _ = field_catalog.load_catalog(session)
    prospective = field_catalog.catalog_with_field(
        catalog,
        _prospective_meta(
            payload,
            label=label,
            default_formula=default_formula,
            display_order=display_order,
        ),
    )
    errors, warnings = validate_catalog_against_schemes(session, prospective)
    if errors:
        raise _formula_invalid(errors)

    row = SalaryFieldDef(
        field_key=payload.field_key,
        label=label,
        category=payload.category,
        calc_mode=payload.calc_mode,
        source_key=(
            payload.field_key
            if payload.calc_mode is SalaryFieldCalcMode.IMPORT
            else None
        ),
        fixed_value=payload.fixed_value,
        default_formula=default_formula,
        display_order=display_order,
        visible=payload.visible,
        is_system=False,
        is_active=True,
        note=payload.note,
    )
    session.add(row)
    try:
        revisions.append_revision(
            session,
            entity_type=ENTITY_TYPE,
            entity_id=row.id,
            snapshot=_snapshot(row),
            change_note=None,
            actor=actor,
        )
        session.commit()
    except IntegrityError:
        session.rollback()
        raise _invalid("field_key", DUPLICATE_KEY_MESSAGE)
    session.refresh(row)
    public = _public_many(session, [row])[0]
    return public.model_copy(update={"warnings": public_warnings(warnings)})


def _lock_field(session: Session, field_def_id: uuid.UUID) -> SalaryFieldDef:
    """Lock the row so concurrent saves serialise their revision numbers."""
    field = session.exec(
        select(SalaryFieldDef)
        .where(SalaryFieldDef.id == field_def_id)
        .with_for_update()
    ).first()
    if field is None:
        raise DomainError(PayrollErrorCode.NOT_FOUND, NOT_FOUND_MESSAGE)
    return field


def _ensure_unique_label(
    session: Session, *, label: str, field_def_id: uuid.UUID
) -> None:
    existing = session.exec(
        select(SalaryFieldDef.id).where(
            SalaryFieldDef.label == label,
            SalaryFieldDef.id != field_def_id,
        )
    ).first()
    if existing is not None:
        raise _invalid("label", DUPLICATE_LABEL_MESSAGE)


def _referenced_field_blockers(
    session: Session, catalog: FieldCatalog, field_key: str
) -> DomainError | None:
    schemes = schemes_referencing_field(session, catalog, field_key=field_key)
    if not schemes:
        return None
    blockers = [
        Blocker(
            type="calc_scheme",
            id=scheme.id,
            code=scheme.calc_code,
            label=f"{scheme.calc_code} {scheme.calc_name}",
        )
        for scheme in schemes[:PAYROLL_MAX_BLOCKERS]
    ]
    message = f"仍有 {len(schemes)} 个计算方案引用该字段"
    return DomainError(
        PayrollErrorCode.DEACTIVATE_BLOCKED,
        f"无法停用：{message}",
        field_errors={"is_active": message},
        blockers=blockers,
        blocker_count=len(schemes),
    )


def _validated_changes(
    session: Session,
    field: SalaryFieldDef,
    changes: dict[str, Any],
) -> dict[str, Any]:
    """Validate and normalize the editable subset before mutating the row."""
    validated = dict(changes)

    if "label" in validated:
        label = str(validated["label"]).strip()
        if not label:
            raise _invalid("label", "字段名不能为空")
        _ensure_unique_label(session, label=label, field_def_id=field.id)
        validated["label"] = label

    if "default_formula" in validated:
        if field.calc_mode is not SalaryFieldCalcMode.FORMULA:
            raise _invalid("default_formula", "只有公式字段可以设置默认公式")
        raw = validated["default_formula"]
        normalized = normalize_formula(raw) if raw is not None else None
        if not normalized:
            normalized = None
        if not field.is_system and normalized is None:
            raise _invalid("default_formula", "自定义公式字段必须提供非空默认公式")
        validated["default_formula"] = normalized

    if "fixed_value" in validated:
        if field.calc_mode is not SalaryFieldCalcMode.FIXED:
            raise _invalid("fixed_value", "只有固定金额字段可以设置金额")
        fixed_value = validated["fixed_value"]
        if fixed_value is None:
            raise _invalid("fixed_value", "固定金额字段必须提供金额")
        if not is_representable(fixed_value, category=field.category):
            raise _invalid(
                "fixed_value", "固定值必须符合字段精度（金额 2 位、其他最多 4 位小数）"
            )

    if "is_active" in validated:
        if validated["is_active"] is None:
            raise _invalid("is_active", "该字段不能为空")
        if field.is_system and validated["is_active"] is False:
            raise _invalid("is_active", "系统字段不能停用，只能隐藏")

    return validated


def _prospective_update_meta(
    field: SalaryFieldDef, changes: dict[str, Any]
) -> FieldMeta:
    return FieldMeta(
        field_key=field.field_key,
        label=changes.get("label", field.label),
        category=field.category,
        calc_mode=field.calc_mode,
        source_key=field.source_key,
        default_formula=changes.get("default_formula", field.default_formula),
        fixed_value=changes.get("fixed_value", field.fixed_value),
        display_order=changes.get("display_order", field.display_order),
        visible=changes.get("visible", field.visible),
        is_system=field.is_system,
        is_active=changes.get("is_active", field.is_active),
    )


def _validate_formula_change(
    session: Session,
    catalog: FieldCatalog,
    field: SalaryFieldDef,
    changes: dict[str, Any],
) -> list[FormulaWarningPublic]:
    """Validate a default-formula edit or reactivation against every scheme."""
    prospective = field_catalog.catalog_with_field(
        catalog, _prospective_update_meta(field, changes)
    )
    default_formula = prospective.fields_by_key[field.field_key].default_formula
    if default_formula:
        try:
            compile_formula(
                default_formula,
                field_key=field.field_key,
                catalog=prospective,
            )
        except FormulaError as error:
            raise _formula_invalid([(None, error)]) from error
    errors, warnings = validate_catalog_against_schemes(session, prospective)
    if errors:
        raise _formula_invalid(errors)
    return public_warnings(warnings)


def update_field_def(
    session: Session,
    field_def_id: uuid.UUID,
    payload: FieldDefUpdate,
    *,
    actor: User,
) -> FieldDefPublic:
    """Apply the editable subset, validate, and append a full revision."""
    field = _lock_field(session, field_def_id)
    revision_no = revisions.current_revision_no(
        session, entity_type=ENTITY_TYPE, entity_id=field.id
    )
    if payload.base_revision_no != revision_no:
        raise revisions.revision_conflict_error()

    excluded = {"base_revision_no", "change_note"}
    changes = {
        name: getattr(payload, name)
        for name in payload.model_fields_set
        if name not in excluded
    }
    if not changes:
        session.commit()
        return _public_many(session, [field])[0]

    changes = _validated_changes(session, field, changes)

    catalog, _ = field_catalog.load_catalog(session)
    if "is_active" in changes and changes["is_active"] is False and field.is_active:
        blocking_error = _referenced_field_blockers(session, catalog, field.field_key)
        if blocking_error is not None:
            raise blocking_error

    warnings: list[FormulaWarningPublic] = []
    formula_changed = "default_formula" in changes and (
        changes["default_formula"] != field.default_formula
    )
    reactivated = (
        "is_active" in changes and changes["is_active"] is True and not field.is_active
    )
    if formula_changed or reactivated:
        warnings = _validate_formula_change(session, catalog, field, changes)

    value_changed = (
        changes.get("default_formula", field.default_formula) != field.default_formula
        or changes.get("fixed_value", field.fixed_value) != field.fixed_value
        or changes.get("is_active", field.is_active) != field.is_active
    )

    for name, value in changes.items():
        setattr(field, name, value)
    field.updated_at = get_datetime_utc()
    session.add(field)

    revisions.append_revision(
        session,
        entity_type=ENTITY_TYPE,
        entity_id=field.id,
        snapshot=_snapshot(field),
        change_note=payload.change_note,
        actor=actor,
    )
    if value_changed:
        config_staleness.mark_field_def_months_stale(session, field_def_id=field.id)
    try:
        session.commit()
    except IntegrityError:
        session.rollback()
        raise _invalid("label", DUPLICATE_LABEL_MESSAGE) from None
    session.refresh(field)
    public = _public_many(session, [field])[0]
    return public.model_copy(update={"warnings": warnings})


def list_field_revisions(
    session: Session, field_def_id: uuid.UUID, *, skip: int, limit: int
) -> ConfigRevisionsPublic:
    """List one field's revisions newest first."""
    _get_field_or_404(session, field_def_id)
    return revisions.list_revisions(
        session,
        entity_type=ENTITY_TYPE,
        entity_id=field_def_id,
        skip=skip,
        limit=limit,
    )


def get_field_revision(
    session: Session, field_def_id: uuid.UUID, revision_id: uuid.UUID
) -> ConfigRevisionPublic:
    """Return one revision, scoped to its field definition."""
    _get_field_or_404(session, field_def_id)
    return revisions.get_revision_or_404(
        session,
        entity_type=ENTITY_TYPE,
        entity_id=field_def_id,
        revision_id=revision_id,
    )
