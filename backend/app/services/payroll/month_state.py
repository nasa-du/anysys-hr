"""Payroll-month row creation, locking, and editability.

The month row is created lazily by the first committed import or manual
write (spec 7.2 and 8.3). Import commit and manual input serialize on the
month row with ``SELECT ... FOR UPDATE`` and reject confirmed or paid months.
The calculation slice owns the session-level advisory lock used across its
multiple transactions.
"""

import uuid
from datetime import date

from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, col, select

from app.core.errors import DomainError
from app.enums import PayrollMonthStatus
from app.models import PayrollMonth, get_datetime_utc
from app.services.payroll.errors import PAYROLL_ERROR_MESSAGES, PayrollErrorCode

__all__ = [
    "editability_block",
    "ensure_month_editable",
    "existing_month",
    "get_or_create_month",
]


def existing_month(
    session: Session,
    company_id: uuid.UUID,
    month: date,
    *,
    for_update: bool = False,
) -> PayrollMonth | None:
    """Return one company-month row, optionally locking it for a write."""
    statement = select(PayrollMonth).where(
        col(PayrollMonth.company_id) == company_id,
        col(PayrollMonth.month) == month.replace(day=1),
    )
    if for_update:
        statement = statement.with_for_update()
    return session.exec(statement).first()


def get_or_create_month(
    session: Session, company_id: uuid.UUID, month: date
) -> PayrollMonth:
    """Return the month row, creating and locking it on first use."""
    month_start = month.replace(day=1)
    existing = existing_month(session, company_id, month_start, for_update=True)
    if existing is not None:
        return existing

    now = get_datetime_utc()
    month_row = PayrollMonth(
        company_id=company_id,
        month=month_start,
        status=PayrollMonthStatus.DRAFT,
        input_version=0,
        created_at=now,
        updated_at=now,
    )
    try:
        with session.begin_nested():
            session.add(month_row)
            session.flush()
    except IntegrityError:
        # Another request created the row between the select and the insert.
        existing = existing_month(session, company_id, month_start, for_update=True)
        if existing is None:
            raise
        return existing
    return month_row


def editability_block(month: PayrollMonth) -> PayrollErrorCode | None:
    """Return the domain code that blocks input writes, or None."""
    if month.status == PayrollMonthStatus.CONFIRMED:
        return PayrollErrorCode.MONTH_CONFIRMED
    if month.status == PayrollMonthStatus.PAID:
        return PayrollErrorCode.MONTH_PAID
    return None


def ensure_month_editable(month: PayrollMonth) -> None:
    """Reject input writes into a confirmed or paid month."""
    code = editability_block(month)
    if code is not None:
        raise DomainError(code, PAYROLL_ERROR_MESSAGES[code])
