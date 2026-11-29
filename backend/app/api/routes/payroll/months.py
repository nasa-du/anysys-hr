"""Payroll month lifecycle endpoints (spec 12.3.10).

Fifteen routes cover the month list/get, checklist, calculate,
confirm/unconfirm/pay/unlock, empty-draft delete, company-wide recalculation,
and the run/snapshot/event history reads. Browsing a missing month returns a
synthetic draft and never writes.
"""

import uuid
from datetime import date
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Path, Query

from app.api.deps import CurrentUser, SessionDep, payroll_access
from app.core.errors import ErrorResponse
from app.models import Message
from app.schemas_payroll.common import MONTH_PATTERN
from app.schemas_payroll.months import (
    PayrollCalcRunPublic,
    PayrollCalcRunsPublic,
    PayrollChecklistPublic,
    PayrollMonthEventsPublic,
    PayrollMonthPublic,
    PayrollMonthSnapshotPublic,
    PayrollMonthSnapshotsPublic,
    PayrollMonthsPublic,
    PayrollMonthUnlock,
    RecalcAllPublic,
    RecalculateAllRequest,
)
from app.services.payroll import months as month_service

router = APIRouter(
    prefix="/payroll",
    tags=["payroll-months"],
    dependencies=[Depends(payroll_access)],
)

ERROR_RESPONSES: dict[int | str, dict[str, Any]] = {
    404: {"model": ErrorResponse},
    409: {"model": ErrorResponse},
    422: {"model": ErrorResponse},
}

Skip = Annotated[int, Query(ge=0)]
Limit = Annotated[int, Query(ge=1, le=500)]
PayrollMonthPath = Annotated[str, Path(pattern=MONTH_PATTERN)]
Year = Annotated[int, Query(ge=1900, le=2200)]


def _month_start(value: str) -> date:
    return date.fromisoformat(f"{value}-01")


@router.get("/months/", response_model=PayrollMonthsPublic, responses=ERROR_RESPONSES)
def read_payroll_months(
    session: SessionDep,
    company_id: uuid.UUID,
    year: Year | None = None,
) -> Any:
    """List existing payroll months; browsing never creates a row."""
    return month_service.list_months(session, company_id=company_id, year=year)


@router.post(
    "/months/recalculate-all",
    response_model=RecalcAllPublic,
    responses=ERROR_RESPONSES,
)
def recalculate_all_payroll_months(
    session: SessionDep,
    current_user: CurrentUser,
    payload: RecalculateAllRequest,
) -> Any:
    """Recalculate every eligible draft/calculated month independently."""
    return month_service.recalculate_all(
        session, company_id=payload.company_id, actor=current_user
    )


@router.get(
    "/months/{month}",
    response_model=PayrollMonthPublic,
    responses=ERROR_RESPONSES,
)
def read_payroll_month(
    session: SessionDep,
    company_id: uuid.UUID,
    month: PayrollMonthPath,
) -> Any:
    """Return a month, or a synthetic draft when the row does not exist."""
    return month_service.get_month(
        session, company_id=company_id, month=_month_start(month)
    )


@router.get(
    "/months/{month}/checklist",
    response_model=PayrollChecklistPublic,
    responses=ERROR_RESPONSES,
)
def read_payroll_month_checklist(
    session: SessionDep,
    company_id: uuid.UUID,
    month: PayrollMonthPath,
) -> Any:
    """Return the calculation prerequisites and confirmation/payment gates."""
    return month_service.checklist(
        session, company_id=company_id, month=_month_start(month)
    )


@router.post(
    "/months/{month}/calculate",
    response_model=PayrollCalcRunPublic,
    responses=ERROR_RESPONSES,
)
def calculate_payroll_month(
    session: SessionDep,
    current_user: CurrentUser,
    company_id: uuid.UUID,
    month: PayrollMonthPath,
    refresh_attendance: bool = False,
) -> Any:
    """Calculate one month; failures keep their run and touch no results."""
    return month_service.calculate_month(
        session,
        company_id=company_id,
        month=_month_start(month),
        actor=current_user,
        refresh_attendance=refresh_attendance,
    )


@router.post(
    "/months/{month}/confirm",
    response_model=PayrollMonthPublic,
    responses=ERROR_RESPONSES,
)
def confirm_payroll_month(
    session: SessionDep,
    current_user: CurrentUser,
    company_id: uuid.UUID,
    month: PayrollMonthPath,
) -> Any:
    """Confirm a calculated month after the freshness gates pass."""
    return month_service.confirm_month(
        session,
        company_id=company_id,
        month=_month_start(month),
        actor=current_user,
    )


@router.post(
    "/months/{month}/unconfirm",
    response_model=PayrollMonthPublic,
    responses=ERROR_RESPONSES,
)
def unconfirm_payroll_month(
    session: SessionDep,
    current_user: CurrentUser,
    company_id: uuid.UUID,
    month: PayrollMonthPath,
) -> Any:
    """Return a confirmed month to calculated without touching results."""
    return month_service.unconfirm_month(
        session,
        company_id=company_id,
        month=_month_start(month),
        actor=current_user,
    )


@router.post(
    "/months/{month}/pay",
    response_model=PayrollMonthPublic,
    responses=ERROR_RESPONSES,
)
def pay_payroll_month(
    session: SessionDep,
    current_user: CurrentUser,
    company_id: uuid.UUID,
    month: PayrollMonthPath,
) -> Any:
    """Pay a confirmed month and append a self-contained snapshot."""
    return month_service.pay_month(
        session,
        company_id=company_id,
        month=_month_start(month),
        actor=current_user,
    )


@router.post(
    "/months/{month}/unlock",
    response_model=PayrollMonthPublic,
    responses=ERROR_RESPONSES,
)
def unlock_payroll_month(
    session: SessionDep,
    current_user: CurrentUser,
    company_id: uuid.UUID,
    month: PayrollMonthPath,
    payload: PayrollMonthUnlock,
) -> Any:
    """Unlock a paid month back to confirmed; snapshots are retained."""
    return month_service.unlock_month(
        session,
        company_id=company_id,
        month=_month_start(month),
        payload=payload,
        actor=current_user,
    )


@router.delete(
    "/months/{month}",
    response_model=Message,
    responses=ERROR_RESPONSES,
)
def delete_payroll_month(
    session: SessionDep,
    company_id: uuid.UUID,
    month: PayrollMonthPath,
) -> Any:
    """Delete only an empty draft month."""
    return month_service.delete_month(
        session, company_id=company_id, month=_month_start(month)
    )


@router.get(
    "/months/{month}/calc-runs/",
    response_model=PayrollCalcRunsPublic,
    responses=ERROR_RESPONSES,
)
def read_payroll_calc_runs(
    session: SessionDep,
    company_id: uuid.UUID,
    month: PayrollMonthPath,
    skip: Skip = 0,
    limit: Limit = 100,
) -> Any:
    """List calculation runs newest first, including failed runs."""
    return month_service.list_calc_runs(
        session,
        company_id=company_id,
        month=_month_start(month),
        skip=skip,
        limit=limit,
    )


@router.get(
    "/calc-runs/{calc_run_id}",
    response_model=PayrollCalcRunPublic,
    responses=ERROR_RESPONSES,
)
def read_payroll_calc_run(
    session: SessionDep,
    company_id: uuid.UUID,
    calc_run_id: uuid.UUID,
    include_snapshot: bool = False,
) -> Any:
    """Get one calculation run, optionally with its frozen snapshots."""
    return month_service.get_calc_run(
        session,
        company_id=company_id,
        calc_run_id=calc_run_id,
        include_snapshot=include_snapshot,
    )


@router.get(
    "/months/{month}/snapshots/",
    response_model=PayrollMonthSnapshotsPublic,
    responses=ERROR_RESPONSES,
)
def read_payroll_month_snapshots(
    session: SessionDep,
    company_id: uuid.UUID,
    month: PayrollMonthPath,
    skip: Skip = 0,
    limit: Limit = 100,
) -> Any:
    """List paid snapshot versions newest first."""
    return month_service.list_snapshots(
        session,
        company_id=company_id,
        month=_month_start(month),
        skip=skip,
        limit=limit,
    )


@router.get(
    "/snapshots/{snapshot_id}",
    response_model=PayrollMonthSnapshotPublic,
    responses=ERROR_RESPONSES,
)
def read_payroll_month_snapshot(
    session: SessionDep,
    company_id: uuid.UUID,
    snapshot_id: uuid.UUID,
    include_payload: bool = False,
) -> Any:
    """Get one paid snapshot, optionally with its self-contained payload."""
    return month_service.get_snapshot(
        session,
        company_id=company_id,
        snapshot_id=snapshot_id,
        include_payload=include_payload,
    )


@router.get(
    "/months/{month}/events/",
    response_model=PayrollMonthEventsPublic,
    responses=ERROR_RESPONSES,
)
def read_payroll_month_events(
    session: SessionDep,
    company_id: uuid.UUID,
    month: PayrollMonthPath,
    skip: Skip = 0,
    limit: Limit = 100,
) -> Any:
    """List month events newest first."""
    return month_service.list_events(
        session,
        company_id=company_id,
        month=_month_start(month),
        skip=skip,
        limit=limit,
    )
