"""System-wide statutory parameters with append-only revisions.

Global parameters carry tax, social-insurance, and tier values shared by every
company. Keys are immutable and unique; a value is either numeric or JSON,
never both. Only active numeric parameters are exposed to formulas as
``{key}``, so deactivating one makes the next formula save fail with
``formula_unknown_parameter`` until it is re-pointed. Every edit appends a
configuration revision for the calculation snapshot; value-affecting edits
mark eligible current months ``config_stale`` system-wide.
"""

import uuid
from typing import Any

from sqlalchemy import ColumnElement, func, or_
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, col, select

from app.core.errors import DomainError
from app.enums import PayrollConfigEntityType, PayrollGlobalParamType
from app.models import (
    PayrollGlobalParam,
    SalaryFieldDef,
    User,
    get_datetime_utc,
)
from app.schemas_payroll.common import compact_decimal
from app.schemas_payroll.config import (
    VALUE_TYPE_MISMATCH_MESSAGE,
    ConfigRevisionPublic,
    ConfigRevisionsPublic,
    GlobalParamCreate,
    GlobalParamPublic,
    GlobalParamsPublic,
    GlobalParamUpdate,
)
from app.services.common import paginate
from app.services.payroll import config_staleness, revisions
from app.services.payroll.errors import PayrollErrorCode
from app.services.payroll.formula.catalog import (
    COMPOSITION_INPUT_KEYS,
    FUNCTION_NAMES,
    WORKDAY_PARAMETER_KEYS,
)

NOT_FOUND_MESSAGE = "全局参数不存在"
DUPLICATE_KEY_MESSAGE = "全局参数键已存在"
RESERVED_KEY_MESSAGE = "参数键与现有字段或保留字冲突"

ENTITY_TYPE = PayrollConfigEntityType.PAYROLL_GLOBAL_PARAM
RESERVED_PARAMETER_KEYS = (
    COMPOSITION_INPUT_KEYS | FUNCTION_NAMES | WORKDAY_PARAMETER_KEYS
)


def _duplicate_key_error() -> DomainError:
    return DomainError(
        PayrollErrorCode.DUPLICATE_CODE,
        DUPLICATE_KEY_MESSAGE,
        field_errors={"key": DUPLICATE_KEY_MESSAGE},
    )


def _reserved_key_error() -> DomainError:
    return DomainError(
        PayrollErrorCode.INVALID_GLOBAL_PARAM,
        RESERVED_KEY_MESSAGE,
        field_errors={"key": RESERVED_KEY_MESSAGE},
    )


def _value_shape_error(field: str, message: str) -> DomainError:
    return DomainError(
        PayrollErrorCode.INVALID_GLOBAL_PARAM,
        VALUE_TYPE_MISMATCH_MESSAGE,
        field_errors={field: message},
    )


def _get_param_or_404(session: Session, param_id: uuid.UUID) -> PayrollGlobalParam:
    param = session.get(PayrollGlobalParam, param_id)
    if param is None:
        raise DomainError(PayrollErrorCode.NOT_FOUND, NOT_FOUND_MESSAGE)
    return param


def _lock_param(session: Session, param_id: uuid.UUID) -> PayrollGlobalParam:
    """Lock the row so concurrent edits serialise their revision numbers."""
    param = session.exec(
        select(PayrollGlobalParam)
        .where(PayrollGlobalParam.id == param_id)
        .with_for_update()
    ).first()
    if param is None:
        raise DomainError(PayrollErrorCode.NOT_FOUND, NOT_FOUND_MESSAGE)
    return param


def _snapshot(param: PayrollGlobalParam) -> dict[str, Any]:
    """Return the complete key/value snapshot stored on every revision."""
    return {
        "key": param.key,
        "label": param.label,
        "category": param.category,
        "value_type": param.value_type.value,
        "numeric_value": (
            compact_decimal(param.numeric_value)
            if param.numeric_value is not None
            else None
        ),
        "json_value": param.json_value,
        "display_order": param.display_order,
        "is_active": param.is_active,
        "note": param.note,
    }


def _public(param: PayrollGlobalParam, revision_no: int) -> GlobalParamPublic:
    return GlobalParamPublic(
        id=param.id,
        key=param.key,
        label=param.label,
        category=param.category,
        value_type=param.value_type,
        numeric_value=param.numeric_value,
        json_value=param.json_value,
        display_order=param.display_order,
        is_active=param.is_active,
        note=param.note,
        created_at=param.created_at,
        updated_at=param.updated_at,
        revision_no=revision_no,
    )


def _public_many(
    session: Session, params: list[PayrollGlobalParam]
) -> list[GlobalParamPublic]:
    revision_numbers = revisions.latest_revision_numbers(
        session, entity_type=ENTITY_TYPE, entity_ids=[param.id for param in params]
    )
    return [_public(param, revision_numbers.get(param.id, 0)) for param in params]


def _public_one(session: Session, param: PayrollGlobalParam) -> GlobalParamPublic:
    return _public_many(session, [param])[0]


def _next_display_order(session: Session) -> int:
    """Append new parameters after the current largest display order."""
    max_order = session.exec(select(func.max(PayrollGlobalParam.display_order))).one()
    return (max_order or 0) + 10


def _reserved_key_exists(session: Session, key: str) -> bool:
    if key in RESERVED_PARAMETER_KEYS:
        return True
    field_id = session.exec(
        select(SalaryFieldDef.id).where(SalaryFieldDef.field_key == key)
    ).first()
    return field_id is not None


def list_global_params(
    session: Session,
    *,
    category: str | None,
    value_type: PayrollGlobalParamType | None,
    is_active: bool | None,
    keyword: str | None,
    skip: int,
    limit: int,
) -> GlobalParamsPublic:
    """List system-wide parameters in display order."""
    statement = select(PayrollGlobalParam)
    count_statement = select(func.count()).select_from(PayrollGlobalParam)

    filters: list[ColumnElement[bool]] = []
    if category is not None:
        filters.append(col(PayrollGlobalParam.category) == category)
    if value_type is not None:
        filters.append(col(PayrollGlobalParam.value_type) == value_type)
    if is_active is not None:
        filters.append(col(PayrollGlobalParam.is_active) == is_active)
    normalized_keyword = keyword.strip() if keyword else ""
    if normalized_keyword:
        pattern = f"%{normalized_keyword}%"
        filters.append(
            or_(
                col(PayrollGlobalParam.key).ilike(pattern),
                col(PayrollGlobalParam.label).ilike(pattern),
            )
        )
    statement = statement.where(*filters)
    count_statement = count_statement.where(*filters)

    statement = statement.order_by(
        col(PayrollGlobalParam.display_order).asc(),
        col(PayrollGlobalParam.key).asc(),
    )
    items, count = paginate(session, statement, count_statement, skip=skip, limit=limit)
    return GlobalParamsPublic(data=_public_many(session, items), count=count)


def get_global_param(session: Session, param_id: uuid.UUID) -> GlobalParamPublic:
    """Return one system-wide parameter with its revision number."""
    return _public_one(session, _get_param_or_404(session, param_id))


def create_global_param(
    session: Session,
    payload: GlobalParamCreate,
    *,
    actor: User,
) -> GlobalParamPublic:
    """Create a parameter and revision 1 in one transaction."""
    existing = session.exec(
        select(PayrollGlobalParam.id).where(PayrollGlobalParam.key == payload.key)
    ).first()
    if existing is not None:
        raise _duplicate_key_error()
    if _reserved_key_exists(session, payload.key):
        raise _reserved_key_error()

    param = PayrollGlobalParam(
        key=payload.key,
        label=payload.label,
        category=payload.category,
        value_type=payload.value_type,
        numeric_value=payload.numeric_value,
        json_value=payload.json_value,
        display_order=(
            payload.display_order
            if payload.display_order is not None
            else _next_display_order(session)
        ),
        is_active=payload.is_active,
        note=payload.note,
    )
    session.add(param)
    try:
        revisions.append_revision(
            session,
            entity_type=ENTITY_TYPE,
            entity_id=param.id,
            snapshot=_snapshot(param),
            change_note=None,
            actor=actor,
        )
        session.commit()
    except IntegrityError:
        session.rollback()
        raise _duplicate_key_error()
    session.refresh(param)
    return _public_one(session, param)


def update_global_param(
    session: Session,
    param_id: uuid.UUID,
    payload: GlobalParamUpdate,
    *,
    actor: User,
) -> GlobalParamPublic:
    """Apply in-place changes and append a revision guarded by the caller's."""
    param = _lock_param(session, param_id)
    revision_no = revisions.current_revision_no(
        session, entity_type=ENTITY_TYPE, entity_id=param.id
    )
    if payload.base_revision_no != revision_no:
        raise revisions.revision_conflict_error()

    changes = payload.change_fields()
    if not changes:
        session.commit()
        return _public_one(session, param)

    if param.value_type is PayrollGlobalParamType.NUMBER:
        if "json_value" in changes:
            raise _value_shape_error("json_value", "该参数为数值类型，只能修改数值")
        if "numeric_value" in changes and changes["numeric_value"] is None:
            raise _value_shape_error("numeric_value", "数值参数必须提供数值")
    else:
        if "numeric_value" in changes:
            raise _value_shape_error(
                "numeric_value", "该参数为 JSON 类型，只能修改 JSON 值"
            )
        if "json_value" in changes and changes["json_value"] is None:
            raise _value_shape_error("json_value", "JSON 参数必须提供 JSON 值")

    value_changed = any(
        key in changes and changes[key] != getattr(param, key)
        for key in ("numeric_value", "json_value")
    )
    active_changed = "is_active" in changes and changes["is_active"] != param.is_active

    for field, value in changes.items():
        setattr(param, field, value)
    param.updated_at = get_datetime_utc()
    session.add(param)

    revisions.append_revision(
        session,
        entity_type=ENTITY_TYPE,
        entity_id=param.id,
        snapshot=_snapshot(param),
        change_note=payload.change_note,
        actor=actor,
    )
    if value_changed or active_changed:
        config_staleness.mark_global_param_months_stale(
            session, global_param_id=param.id
        )
    session.commit()
    session.refresh(param)
    return _public_one(session, param)


def list_global_revisions(
    session: Session, param_id: uuid.UUID, *, skip: int, limit: int
) -> ConfigRevisionsPublic:
    """List one parameter's revisions newest first."""
    _get_param_or_404(session, param_id)
    return revisions.list_revisions(
        session,
        entity_type=ENTITY_TYPE,
        entity_id=param_id,
        skip=skip,
        limit=limit,
    )


def get_global_revision(
    session: Session, param_id: uuid.UUID, revision_id: uuid.UUID
) -> ConfigRevisionPublic:
    """Return one revision, scoped to its parameter."""
    _get_param_or_404(session, param_id)
    return revisions.get_revision_or_404(
        session,
        entity_type=ENTITY_TYPE,
        entity_id=param_id,
        revision_id=revision_id,
    )
