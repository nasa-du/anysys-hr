"""Company-scoped workday parameters with append-only revisions.

A workday parameter set holds average pay days, daily hours, three overtime
multipliers, and the minimum wage used in formulas as ``{min_wage}``. Edits are
in place and append a configuration revision; value-affecting edits mark
affected eligible current months ``config_stale``. A parameter referenced by
any position assembly cannot be deactivated, and there is no hard delete.
``min_wage_note`` records region/effective-date context but is informational.
"""

import uuid
from decimal import Decimal
from typing import Any

from sqlalchemy import ColumnElement, func, or_
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, col, select

from app.core.errors import DomainError
from app.enums import PayrollConfigEntityType
from app.models import (
    Position,
    PositionPayrollConfig,
    User,
    WorkdayParam,
    get_datetime_utc,
)
from app.schemas_payroll.config import (
    ConfigRevisionPublic,
    ConfigRevisionsPublic,
    WorkdayParamCreate,
    WorkdayParamPositionPublic,
    WorkdayParamPublic,
    WorkdayParamsPublic,
    WorkdayParamUpdate,
)
from app.services.common import paginate
from app.services.companies import get_company_or_404
from app.services.payroll import config_staleness, revisions
from app.services.payroll.common import position_blockers
from app.services.payroll.errors import PayrollErrorCode

NOT_FOUND_MESSAGE = "工作日参数不存在"
DUPLICATE_CODE_MESSAGE = "工作日参数编码已存在"
DEACTIVATE_FIELD_MESSAGE = "仍有岗位引用该工作日参数"

ENTITY_TYPE = PayrollConfigEntityType.WORKDAY_PARAM
WORKDAY_VALUE_KEYS: tuple[str, ...] = (
    "avg_pay_days",
    "work_hours",
    "ot_mult_weekday",
    "ot_mult_weekend",
    "ot_mult_holiday",
    "min_wage",
)


def _duplicate_code_error() -> DomainError:
    return DomainError(
        PayrollErrorCode.DUPLICATE_CODE,
        DUPLICATE_CODE_MESSAGE,
        field_errors={"workday_code": DUPLICATE_CODE_MESSAGE},
    )


def _get_workday_or_404(session: Session, param_id: uuid.UUID) -> WorkdayParam:
    workday = session.get(WorkdayParam, param_id)
    if workday is None:
        raise DomainError(PayrollErrorCode.NOT_FOUND, NOT_FOUND_MESSAGE)
    return workday


def _lock_workday(session: Session, param_id: uuid.UUID) -> WorkdayParam:
    """Lock the row so concurrent edits serialise their revision numbers."""
    workday = session.exec(
        select(WorkdayParam).where(WorkdayParam.id == param_id).with_for_update()
    ).first()
    if workday is None:
        raise DomainError(PayrollErrorCode.NOT_FOUND, NOT_FOUND_MESSAGE)
    return workday


def _decimal_text(value: Decimal) -> str:
    """Render a workday numeric column at its stored two-decimal scale."""
    return str(value.quantize(Decimal("0.01")))


def _snapshot(workday: WorkdayParam) -> dict[str, Any]:
    """Return the complete aggregate snapshot stored on every revision."""
    return {
        "company_id": str(workday.company_id),
        "workday_code": workday.workday_code,
        "workday_name": workday.workday_name,
        "avg_pay_days": _decimal_text(workday.avg_pay_days),
        "work_hours": _decimal_text(workday.work_hours),
        "ot_mult_weekday": _decimal_text(workday.ot_mult_weekday),
        "ot_mult_weekend": _decimal_text(workday.ot_mult_weekend),
        "ot_mult_holiday": _decimal_text(workday.ot_mult_holiday),
        "min_wage": _decimal_text(workday.min_wage),
        "min_wage_note": workday.min_wage_note,
        "note": workday.note,
        "is_active": workday.is_active,
    }


def _usage_positions(
    session: Session, param_ids: list[uuid.UUID]
) -> dict[uuid.UUID, list[Position]]:
    if not param_ids:
        return {}
    rows = session.exec(
        select(PositionPayrollConfig.workday_param_id, Position)
        .select_from(PositionPayrollConfig)
        .join(Position, col(PositionPayrollConfig.position_id) == col(Position.id))
        .where(col(PositionPayrollConfig.workday_param_id).in_(param_ids))
        .order_by(col(Position.position_code).asc())
    ).all()
    positions: dict[uuid.UUID, list[Position]] = {}
    for param_id, position in rows:
        positions.setdefault(param_id, []).append(position)
    return positions


def _public_many(
    session: Session, workdays: list[WorkdayParam]
) -> list[WorkdayParamPublic]:
    if not workdays:
        return []
    param_ids = [workday.id for workday in workdays]
    revision_numbers = revisions.latest_revision_numbers(
        session, entity_type=ENTITY_TYPE, entity_ids=param_ids
    )
    positions = _usage_positions(session, param_ids)

    result: list[WorkdayParamPublic] = []
    for workday in workdays:
        usage = positions.get(workday.id, [])
        result.append(
            WorkdayParamPublic(
                id=workday.id,
                company_id=workday.company_id,
                workday_code=workday.workday_code,
                workday_name=workday.workday_name,
                avg_pay_days=workday.avg_pay_days,
                work_hours=workday.work_hours,
                ot_mult_weekday=workday.ot_mult_weekday,
                ot_mult_weekend=workday.ot_mult_weekend,
                ot_mult_holiday=workday.ot_mult_holiday,
                min_wage=workday.min_wage,
                min_wage_note=workday.min_wage_note,
                is_active=workday.is_active,
                note=workday.note,
                created_at=workday.created_at,
                updated_at=workday.updated_at,
                revision_no=revision_numbers.get(workday.id, 0),
                position_count=len(usage),
                positions=[
                    WorkdayParamPositionPublic(
                        id=position.id,
                        position_code=position.position_code,
                        position_name=position.position_name,
                        is_active=position.is_active,
                    )
                    for position in usage
                ],
            )
        )
    return result


def _public_one(session: Session, workday: WorkdayParam) -> WorkdayParamPublic:
    return _public_many(session, [workday])[0]


def list_workday_params(
    session: Session,
    *,
    company_id: uuid.UUID,
    keyword: str | None,
    is_active: bool | None,
    skip: int,
    limit: int,
) -> WorkdayParamsPublic:
    """List one company's workday parameters ordered by business code."""
    get_company_or_404(session, company_id)
    statement = select(WorkdayParam)
    count_statement = select(func.count()).select_from(WorkdayParam)

    filters: list[ColumnElement[bool]] = [col(WorkdayParam.company_id) == company_id]
    normalized_keyword = keyword.strip() if keyword else ""
    if normalized_keyword:
        pattern = f"%{normalized_keyword}%"
        filters.append(
            or_(
                col(WorkdayParam.workday_code).ilike(pattern),
                col(WorkdayParam.workday_name).ilike(pattern),
            )
        )
    if is_active is not None:
        filters.append(col(WorkdayParam.is_active) == is_active)
    statement = statement.where(*filters)
    count_statement = count_statement.where(*filters)

    statement = statement.order_by(col(WorkdayParam.workday_code).asc())
    items, count = paginate(session, statement, count_statement, skip=skip, limit=limit)
    return WorkdayParamsPublic(
        data=_public_many(session, items),
        count=count,
    )


def get_workday_param(session: Session, param_id: uuid.UUID) -> WorkdayParamPublic:
    """Return one parameter set with its revision number and usage positions."""
    return _public_one(session, _get_workday_or_404(session, param_id))


def create_workday_param(
    session: Session,
    payload: WorkdayParamCreate,
    *,
    actor: User,
) -> WorkdayParamPublic:
    """Create the parameter set and revision 1 in one transaction."""
    get_company_or_404(session, payload.company_id)
    existing = session.exec(
        select(WorkdayParam.id).where(
            WorkdayParam.company_id == payload.company_id,
            WorkdayParam.workday_code == payload.workday_code,
        )
    ).first()
    if existing is not None:
        raise _duplicate_code_error()

    workday = WorkdayParam(
        company_id=payload.company_id,
        workday_code=payload.workday_code,
        workday_name=payload.workday_name,
        avg_pay_days=payload.avg_pay_days,
        work_hours=payload.work_hours,
        ot_mult_weekday=payload.ot_mult_weekday,
        ot_mult_weekend=payload.ot_mult_weekend,
        ot_mult_holiday=payload.ot_mult_holiday,
        min_wage=payload.min_wage,
        min_wage_note=payload.min_wage_note,
        is_active=payload.is_active,
        note=payload.note,
    )
    session.add(workday)
    try:
        revisions.append_revision(
            session,
            entity_type=ENTITY_TYPE,
            entity_id=workday.id,
            snapshot=_snapshot(workday),
            change_note=None,
            actor=actor,
        )
        session.commit()
    except IntegrityError:
        session.rollback()
        raise _duplicate_code_error()
    session.refresh(workday)
    return _public_one(session, workday)


def update_workday_param(
    session: Session,
    param_id: uuid.UUID,
    payload: WorkdayParamUpdate,
    *,
    actor: User,
) -> WorkdayParamPublic:
    """Apply in-place changes and append a revision guarded by the caller's."""
    workday = _lock_workday(session, param_id)
    revision_no = revisions.current_revision_no(
        session, entity_type=ENTITY_TYPE, entity_id=workday.id
    )
    if payload.base_revision_no != revision_no:
        raise revisions.revision_conflict_error()

    changes = payload.change_fields()
    if not changes:
        session.commit()
        return _public_one(session, workday)

    if changes.get("is_active") is False and workday.is_active:
        count, blockers = position_blockers(
            session, PositionPayrollConfig.workday_param_id == workday.id
        )
        if count:
            raise DomainError(
                PayrollErrorCode.DEACTIVATE_BLOCKED,
                f"无法停用：仍有 {count} 个岗位引用该工作日参数",
                field_errors={"is_active": DEACTIVATE_FIELD_MESSAGE},
                blockers=blockers,
                blocker_count=count,
            )

    value_changed = any(
        key in changes and changes[key] != getattr(workday, key)
        for key in WORKDAY_VALUE_KEYS
    )
    active_changed = (
        "is_active" in changes and changes["is_active"] != workday.is_active
    )

    for field, value in changes.items():
        setattr(workday, field, value)
    workday.updated_at = get_datetime_utc()
    session.add(workday)

    revisions.append_revision(
        session,
        entity_type=ENTITY_TYPE,
        entity_id=workday.id,
        snapshot=_snapshot(workday),
        change_note=payload.change_note,
        actor=actor,
    )
    if value_changed or active_changed:
        config_staleness.mark_workday_param_months_stale(
            session,
            company_id=workday.company_id,
            workday_param_id=workday.id,
        )
    session.commit()
    session.refresh(workday)
    return _public_one(session, workday)


def list_workday_revisions(
    session: Session, param_id: uuid.UUID, *, skip: int, limit: int
) -> ConfigRevisionsPublic:
    """List one parameter set's revisions newest first."""
    _get_workday_or_404(session, param_id)
    return revisions.list_revisions(
        session,
        entity_type=ENTITY_TYPE,
        entity_id=param_id,
        skip=skip,
        limit=limit,
    )


def get_workday_revision(
    session: Session, param_id: uuid.UUID, revision_id: uuid.UUID
) -> ConfigRevisionPublic:
    """Return one revision, scoped to its parameter set."""
    _get_workday_or_404(session, param_id)
    return revisions.get_revision_or_404(
        session,
        entity_type=ENTITY_TYPE,
        entity_id=param_id,
        revision_id=revision_id,
    )
