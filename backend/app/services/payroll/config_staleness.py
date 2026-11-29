"""Reverse-dependency marking of ``payroll_month.config_stale`` for config.

A composition or workday-parameter change affects only months whose scope
includes an employee in a position whose payroll assembly references that
entity. Global statutory parameters are system-wide, so any eligible current
month may be affected and is marked conservatively. Configuration edits never
rewrite calculated amounts; they only advise that a current month's latest
successful run used older configuration.

Eligible months are current or future calendar months (Asia/Shanghai) that
already have a successful run, that have never been paid, and that still have
no paid snapshot. Historical, draft, and paid months are never marked. The
month rows are locked so the update is ordered after a concurrent calculation's
clear, matching section 5.8.
"""

import uuid
from typing import Any

from sqlmodel import Session, col, select

from app.enums import PayrollConfigEntityType, PayrollMonthStatus
from app.models import (
    Employee,
    PayrollMonth,
    PayrollMonthSnapshot,
    Position,
    PositionPayrollConfig,
    get_datetime_utc,
)
from app.services.payroll.common import current_payroll_month

ELIGIBLE_STATUSES = (PayrollMonthStatus.CALCULATED, PayrollMonthStatus.CONFIRMED)


def _position_scope_exists(company_id: uuid.UUID, reference: Any) -> Any:
    """Whether any employee in a referenced position belongs to the company."""
    return (
        select(Employee.id)
        .join(
            PositionPayrollConfig,
            col(PositionPayrollConfig.position_id) == col(Employee.position_id),
        )
        .join(
            Position,
            col(Position.id) == col(PositionPayrollConfig.position_id),
        )
        .where(
            col(Position.company_id) == company_id,
            reference,
        )
        .exists()
    )


def _mark_eligible_months(
    session: Session,
    *,
    entity_type: PayrollConfigEntityType,
    entity_id: uuid.UUID,
    company_id: uuid.UUID | None,
    scope_exists: Any | None,
) -> int:
    """Mark affected eligible current months and return how many were marked."""
    paid_snapshot_exists = (
        select(PayrollMonthSnapshot.id)
        .where(PayrollMonthSnapshot.payroll_month_id == PayrollMonth.id)
        .exists()
    )
    # Lock every current/future month in scope, not only already-eligible ones.
    # A calculation running on a draft month holds its month row; this save
    # waits there, then re-evaluates the committed status and marks the month
    # stale. Without the broader lock, a first calculation could commit after
    # this save observed a draft month and silently miss the flag (spec 5.8).
    filters: list[Any] = [
        col(PayrollMonth.month) >= current_payroll_month(),
        ~paid_snapshot_exists,
    ]
    if company_id is not None:
        filters.append(col(PayrollMonth.company_id) == company_id)
    if scope_exists is not None:
        filters.append(scope_exists)

    months = session.exec(
        select(PayrollMonth).where(*filters).with_for_update(of=PayrollMonth)
    ).all()

    now = get_datetime_utc()
    detail = {
        "entity_type": entity_type.value,
        "entity_id": str(entity_id),
        "marked_at": now.isoformat(),
    }
    marked = 0
    for month in months:
        if month.status not in ELIGIBLE_STATUSES:
            continue
        month.config_stale = True
        month.config_stale_detail = dict(detail)
        month.updated_at = now
        session.add(month)
        marked += 1
    return marked


def mark_composition_months_stale(
    session: Session,
    *,
    company_id: uuid.UUID,
    comp_id: uuid.UUID,
) -> int:
    """Mark months whose positions reference one composition identity."""
    return _mark_eligible_months(
        session,
        entity_type=PayrollConfigEntityType.COMPENSATION_COMPOSITION,
        entity_id=comp_id,
        company_id=company_id,
        scope_exists=_position_scope_exists(
            company_id, PositionPayrollConfig.comp_id == comp_id
        ),
    )


def mark_workday_param_months_stale(
    session: Session,
    *,
    company_id: uuid.UUID,
    workday_param_id: uuid.UUID,
) -> int:
    """Mark months whose positions reference one workday parameter set."""
    return _mark_eligible_months(
        session,
        entity_type=PayrollConfigEntityType.WORKDAY_PARAM,
        entity_id=workday_param_id,
        company_id=company_id,
        scope_exists=_position_scope_exists(
            company_id,
            PositionPayrollConfig.workday_param_id == workday_param_id,
        ),
    )


def mark_global_param_months_stale(
    session: Session,
    *,
    global_param_id: uuid.UUID,
) -> int:
    """Mark every eligible current month; the parameter is system-wide."""
    return _mark_eligible_months(
        session,
        entity_type=PayrollConfigEntityType.PAYROLL_GLOBAL_PARAM,
        entity_id=global_param_id,
        company_id=None,
        scope_exists=None,
    )


def mark_field_def_months_stale(
    session: Session,
    *,
    field_def_id: uuid.UUID,
) -> int:
    """Mark every eligible current month; field definitions are system-wide."""
    return _mark_eligible_months(
        session,
        entity_type=PayrollConfigEntityType.SALARY_FIELD_DEF,
        entity_id=field_def_id,
        company_id=None,
        scope_exists=None,
    )


def mark_calc_scheme_months_stale(
    session: Session,
    *,
    company_id: uuid.UUID,
    calc_scheme_id: uuid.UUID,
) -> int:
    """Mark months whose positions reference one calculation scheme."""
    return _mark_eligible_months(
        session,
        entity_type=PayrollConfigEntityType.CALC_SCHEME,
        entity_id=calc_scheme_id,
        company_id=company_id,
        scope_exists=_position_scope_exists(
            company_id,
            PositionPayrollConfig.calc_scheme_id == calc_scheme_id,
        ),
    )


def mark_position_config_months_stale(
    session: Session,
    *,
    company_id: uuid.UUID,
    position_id: uuid.UUID,
) -> int:
    """Mark months with an employee in the reassembled position."""
    scope_exists = (
        select(Employee.id).where(col(Employee.position_id) == position_id).exists()
    )
    return _mark_eligible_months(
        session,
        entity_type=PayrollConfigEntityType.POSITION_PAYROLL_CONFIG,
        entity_id=position_id,
        company_id=company_id,
        scope_exists=scope_exists,
    )
