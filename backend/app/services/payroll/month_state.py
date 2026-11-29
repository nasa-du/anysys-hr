"""Payroll-month row creation, locking, and editability.

The month row is created lazily by the first committed import, manual write,
or calculation attempt (spec 7.2 and 8.3). Import commit and manual input
serialize on the month row with ``SELECT ... FOR UPDATE`` and reject confirmed
or paid months.

Calculation creates a ``running`` run in a short transaction before the
result transaction, so its guard is a session-level ``pg_try_advisory_lock``
held across both transactions and released in ``finally`` (spec 8.3). The
lock lives on a dedicated autocommit connection so the pooled session cannot
return it to the pool mid-operation.
"""

import hashlib
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import date

from sqlalchemy import text
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, col, select

from app.core.errors import DomainError
from app.enums import PayrollMonthStatus
from app.models import PayrollMonth, get_datetime_utc
from app.services.payroll.errors import PAYROLL_ERROR_MESSAGES, PayrollErrorCode

__all__ = [
    "calculation_lock",
    "editability_block",
    "ensure_month_editable",
    "existing_month",
    "get_or_create_month",
]


def _calculation_lock_key(company_id: uuid.UUID, month: date) -> int:
    """A deterministic signed 64-bit key; never Python's salted ``hash()``."""
    digest = hashlib.sha256(
        f"payroll-calc:{company_id}:{month.isoformat()}".encode()
    ).digest()
    return int.from_bytes(digest[:8], "big", signed=True)


@contextmanager
def calculation_lock(
    session: Session,
    company_id: uuid.UUID,
    month: date,
    *,
    busy_code: PayrollErrorCode | None = None,
) -> Iterator[None]:
    """Hold the company-month serial lock for the whole operation.

    Calculation, manual input, import commit, confirm, unconfirm, pay, unlock,
    and delete share this lock. A second concurrent operation fails fast with
    ``calc_in_progress`` unless the caller supplies its own conflict code
    (import commit uses ``import_commit_conflict``). The advisory lock is
    session-level and survives the short run-creation transaction, unlike
    ``pg_try_advisory_xact_lock``.
    """
    bind = session.get_bind()
    if not isinstance(bind, Engine):
        raise RuntimeError("payroll calculation requires a session bound to an engine")
    key = _calculation_lock_key(company_id, month)
    connection: Connection = bind.connect().execution_options(
        isolation_level="AUTOCOMMIT"
    )
    acquired = connection.execute(
        text("SELECT pg_try_advisory_lock(:key)"), {"key": key}
    ).scalar_one()
    if not acquired:
        connection.close()
        code = busy_code or PayrollErrorCode.CALC_IN_PROGRESS
        raise DomainError(code, PAYROLL_ERROR_MESSAGES[code])
    try:
        yield
    finally:
        try:
            connection.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": key})
        finally:
            connection.close()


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
