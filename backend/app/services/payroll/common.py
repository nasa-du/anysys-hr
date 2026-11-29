"""Helpers shared by payroll services.

Company checks, the Asia/Shanghai current-month boundary, the operator
display-name snapshot used by versions and revisions, and the position blocker
query used by deactivation guards live here so every payroll slice resolves
them the same way.
"""

from datetime import date, datetime
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import func
from sqlmodel import Session, col, select

from app.core.errors import Blocker
from app.models import Position, PositionPayrollConfig, User
from app.services.common import (
    PAYROLL_MAX_BLOCKERS,
    BlockerQuery,
    collect_blockers,
)

SHANGHAI = ZoneInfo("Asia/Shanghai")
AMOUNT_QUANTUM = Decimal("0.01")


def amount_text(value: Decimal) -> str:
    """Render a payroll amount at the two-decimal input contract."""
    return format(value.quantize(AMOUNT_QUANTUM), "f")


def current_payroll_month() -> date:
    """Return the first day of the current calendar month in Asia/Shanghai."""
    return datetime.now(SHANGHAI).date().replace(day=1)


def user_display_name(user: User) -> str:
    """Snapshot the actor name on versions and revisions."""
    return user.full_name or user.email


def position_blockers(
    session: Session,
    reference: Any,
    *,
    max_entries: int = PAYROLL_MAX_BLOCKERS,
) -> tuple[int, list[Blocker]]:
    """Return positions whose assemblies match one configuration reference."""
    query = BlockerQuery(
        type="position",
        count_statement=select(func.count())
        .select_from(PositionPayrollConfig)
        .where(reference),
        rows_statement=select(
            Position.id, Position.position_code, Position.position_name
        )
        .select_from(PositionPayrollConfig)
        .join(Position, col(PositionPayrollConfig.position_id) == col(Position.id))
        .where(reference)
        .order_by(col(Position.position_code).asc()),
    )
    return collect_blockers(session, [query], max_entries=max_entries)
