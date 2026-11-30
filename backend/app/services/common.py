"""Helpers shared by the Basic Management services."""

from dataclasses import dataclass
from datetime import date, datetime
from typing import Any
from zoneinfo import ZoneInfo

from sqlmodel import Session
from sqlmodel.sql.expression import SelectOfScalar

from app.core.errors import Blocker, BlockerType
from app.enums import EmployeeStatus

SHANGHAI = ZoneInfo("Asia/Shanghai")

MAX_BLOCKERS = 20
# Payroll lists unconfigured or out-of-scope employees in full detail.
PAYROLL_MAX_BLOCKERS = 100

# Employees in these states block deactivation and may be assigned as managers;
# resigned employees never block and cannot be newly assigned.
ACTIVE_EMPLOYEE_STATUSES = (EmployeeStatus.ACTIVE, EmployeeStatus.PROBATION)


def today_shanghai() -> date:
    """The business calendar date; containers run in UTC, users do not."""
    return datetime.now(SHANGHAI).date()


def normalize_code(value: str) -> str:
    return value.strip().upper()


@dataclass(frozen=True)
class BlockerQuery:
    """A single reference source that can block an operation."""

    type: BlockerType
    count_statement: SelectOfScalar[int]
    rows_statement: Any


def collect_blockers(
    session: Session,
    queries: list[BlockerQuery],
    *,
    max_entries: int = MAX_BLOCKERS,
) -> tuple[int, list[Blocker]]:
    """Return the total blocker count and at most ``max_entries`` entries.

    Entries keep the fixed type order of ``queries`` and are ordered by business
    code within a type. ``rows_statement`` must already sort by code. Payroll
    passes ``PAYROLL_MAX_BLOCKERS`` (100); the default stays 20.
    """
    total = sum(session.exec(query.count_statement).one() for query in queries)

    blockers: list[Blocker] = []
    for query in queries:
        remaining = max_entries - len(blockers)
        if remaining <= 0:
            break
        rows = session.exec(query.rows_statement.limit(remaining)).all()
        for row in rows:
            blocker_id, code, name = row
            blockers.append(
                Blocker(
                    type=query.type,
                    id=blocker_id,
                    code=code,
                    label=f"{code} {name}",
                )
            )
    return total, blockers


def paginate[ItemT](
    session: Session,
    statement: SelectOfScalar[ItemT],
    count_statement: SelectOfScalar[int],
    *,
    skip: int,
    limit: int,
) -> tuple[list[ItemT], int]:
    """Return one page and the total count computed before pagination."""
    count = session.exec(count_statement).one()
    items = list(session.exec(statement.offset(skip).limit(limit)).all())
    return items, count
