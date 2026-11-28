"""Reverse-dependency marking of ``payroll_month.config_stale``.

Configuration edits never rewrite calculated amounts; they only advise that a
current month's latest successful run used older configuration. Eligible
months are current or future calendar months (Asia/Shanghai) that already have
a successful run, that have never been paid, and that still have no paid
snapshot. Historical, draft, and paid months are never marked.
"""

import uuid

from sqlmodel import Session, col, select

from app.enums import PayrollConfigEntityType, PayrollMonthStatus
from app.models import PayrollMonth, PayrollMonthSnapshot, get_datetime_utc
from app.services.payroll.common import current_payroll_month

ELIGIBLE_STATUSES = (PayrollMonthStatus.CALCULATED, PayrollMonthStatus.CONFIRMED)


def mark_config_stale(
    session: Session,
    *,
    company_id: uuid.UUID,
    entity_type: PayrollConfigEntityType,
    entity_id: uuid.UUID,
) -> int:
    """Mark eligible current months stale and return how many were marked."""
    paid_snapshot_exists = (
        select(PayrollMonthSnapshot.id)
        .where(PayrollMonthSnapshot.payroll_month_id == PayrollMonth.id)
        .exists()
    )
    months = session.exec(
        select(PayrollMonth).where(
            PayrollMonth.company_id == company_id,
            col(PayrollMonth.month) >= current_payroll_month(),
            col(PayrollMonth.status).in_(ELIGIBLE_STATUSES),
            ~paid_snapshot_exists,
        )
    ).all()

    detail = {
        "entity_type": entity_type.value,
        "entity_id": str(entity_id),
        "marked_at": get_datetime_utc().isoformat(),
    }
    for month in months:
        month.config_stale = True
        month.config_stale_detail = dict(detail)
        month.updated_at = get_datetime_utc()
        session.add(month)
    return len(months)
