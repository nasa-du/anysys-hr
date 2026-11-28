"""Reverse-dependency marking of ``payroll_month.config_stale`` for compositions.

A composition change affects only months whose scope includes an employee in a
position whose payroll assembly references that composition. The closure is
composition -> position assembly -> employees in those positions -> eligible
months. Configuration edits never rewrite calculated amounts; they only advise
that a current month's latest successful run used older configuration.

Eligible months are current or future calendar months (Asia/Shanghai) that
already have a successful run, that have never been paid, and that still have
no paid snapshot. Historical, draft, and paid months are never marked. The
month rows are locked so the update is ordered after a concurrent calculation's
clear, matching section 5.8.
"""

import uuid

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


def mark_composition_months_stale(
    session: Session,
    *,
    company_id: uuid.UUID,
    comp_id: uuid.UUID,
) -> int:
    """Mark eligible affected current months and return how many were marked."""
    affected_scope_exists = (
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
            col(PositionPayrollConfig.comp_id) == comp_id,
        )
        .exists()
    )
    paid_snapshot_exists = (
        select(PayrollMonthSnapshot.id)
        .where(PayrollMonthSnapshot.payroll_month_id == PayrollMonth.id)
        .exists()
    )
    months = session.exec(
        select(PayrollMonth)
        .where(
            PayrollMonth.company_id == company_id,
            col(PayrollMonth.month) >= current_payroll_month(),
            col(PayrollMonth.status).in_(ELIGIBLE_STATUSES),
            ~paid_snapshot_exists,
            affected_scope_exists,
        )
        .with_for_update(of=PayrollMonth)
    ).all()

    detail = {
        "entity_type": PayrollConfigEntityType.COMPENSATION_COMPOSITION.value,
        "entity_id": str(comp_id),
        "marked_at": get_datetime_utc().isoformat(),
    }
    for month in months:
        month.config_stale = True
        month.config_stale_detail = dict(detail)
        month.updated_at = get_datetime_utc()
        session.add(month)
    return len(months)
