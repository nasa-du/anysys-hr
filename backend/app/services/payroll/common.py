"""Helpers shared by payroll services.

Company checks, the Asia/Shanghai current-month boundary, and the operator
display-name snapshot used by versions and revisions live here so every
payroll slice resolves them the same way.
"""

from datetime import date, datetime
from zoneinfo import ZoneInfo

from app.models import User

SHANGHAI = ZoneInfo("Asia/Shanghai")


def current_payroll_month() -> date:
    """Return the first day of the current calendar month in Asia/Shanghai."""
    return datetime.now(SHANGHAI).date().replace(day=1)


def user_display_name(user: User) -> str:
    """Snapshot the actor name on versions and revisions."""
    return user.full_name or user.email
