"""Payroll month lifecycle: state machine, gates, and history (spec 8).

The month row is lazy: browsing a missing month returns a synthetic draft
without writing. Calculation runs are owned by ``calc.runner``; this module
adds confirmation, payment, unlocking, deletion, full recalculation, the
checklist, and the run/snapshot/event history reads.

Every write acquires the deterministic company-month advisory lock
(``month_state.calculation_lock``) and then the month row for update, so it
serializes with calculation, which holds the same lock across both of its
transactions. Failed runs keep their run row and summary; they never touch
the current results or the month status.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from sqlalchemy import func
from sqlmodel import Session, col, select

from app.core.errors import Blocker, DomainError
from app.enums import (
    PayrollCalcRunStatus,
    PayrollImportBatchStatus,
    PayrollMonthEventType,
    PayrollMonthStatus,
)
from app.models import (
    Message,
    PayrollCalcRun,
    PayrollImportBatch,
    PayrollMonth,
    PayrollMonthEvent,
    PayrollMonthSnapshot,
    PayrollResult,
    User,
    get_datetime_utc,
)
from app.schemas_payroll.months import (
    AttendanceMonthState,
    AttendanceStatus,
    CalcRunSummaryPublic,
    ChecklistCheckStatus,
    PayrollAttendanceSourcePublic,
    PayrollCalcRunBriefPublic,
    PayrollCalcRunPublic,
    PayrollCalcRunsPublic,
    PayrollChecklistItemPublic,
    PayrollChecklistPublic,
    PayrollChecklistWarningPublic,
    PayrollMonthBatchPublic,
    PayrollMonthCountsPublic,
    PayrollMonthEventPublic,
    PayrollMonthEventsPublic,
    PayrollMonthPublic,
    PayrollMonthSnapshotPublic,
    PayrollMonthSnapshotsPublic,
    PayrollMonthsPublic,
    PayrollMonthUnlock,
    RecalcAllMonthPublic,
    RecalcAllPublic,
)
from app.services.attendance import read_contract
from app.services.common import paginate
from app.services.companies import get_company_or_404
from app.services.payroll import import_columns, month_state
from app.services.payroll import snapshot as snapshot_service
from app.services.payroll.calc import context, runner
from app.services.payroll.calc.contracts import ConfigContract
from app.services.payroll.common import current_payroll_month, user_display_name
from app.services.payroll.errors import PAYROLL_ERROR_MESSAGES, PayrollErrorCode
from app.services.payroll.formula.errors import FormulaError
from app.services.payroll.formula.scheme import prepare_scheme

MAX_CHECKLIST_ENTRIES = 100

logger = logging.getLogger(__name__)

CALCULATION_BLOCKING_CHECKS = frozenset(
    {
        "employees_in_scope",
        "attendance_locked",
        "attendance_summary_complete",
        "attendance_source_consistent",
        "position_configured",
        "config_active",
        "formulas_valid",
    }
)

CHECK_LABELS: dict[str, str] = {
    "month_state": "月份状态",
    "employees_in_scope": "核算范围",
    "attendance_locked": "考勤已锁定",
    "attendance_summary_complete": "考勤月汇总完整",
    "attendance_source_consistent": "考勤来源一致",
    "position_configured": "岗位已装配薪资",
    "config_active": "配置有效",
    "formulas_valid": "公式有效",
    "latest_run_succeeded": "最近核算成功",
    "input_fresh": "输入未变更",
    "attendance_fresh": "考勤未变更",
    "scope_fresh": "范围未变更",
    "config_stale": "配置更新提示",
    "negative_net": "负实发提示",
}

ATTENDANCE_STATUS_MESSAGES: dict[str, str] = {
    "not_calculated": "尚未核算，无考勤来源可比较",
    "missing": "考勤月不存在",
    "unlocked": "考勤月未锁定",
    "changed": "考勤锁定快照已变化",
    "fresh": "考勤锁定快照与核算批次一致",
}

GATE_ATTENDANCE_MESSAGES: dict[str, str] = {
    "not_calculated": "薪资月份尚未核算",
    "missing": "考勤月不存在，请先完成并锁定考勤",
    "unlocked": "考勤月未锁定，请先锁定考勤",
    "changed": "考勤锁定快照已变化，请刷新考勤并重算",
    "fresh": "",
}

CONFIG_ENTITY_LABELS: dict[str, str] = {
    "compensation_composition": "薪资构成",
    "calc_scheme": "计算方案",
    "workday_param": "工作日参数",
    "salary_field_def": "字段定义",
    "payroll_global_param": "全局参数",
    "position_payroll_config": "岗位装配",
}

NOT_FOUND_MESSAGE = "薪资月份不存在"
RUN_NOT_FOUND_MESSAGE = "核算批次不存在"
SNAPSHOT_NOT_FOUND_MESSAGE = "发放快照不存在"


@dataclass(frozen=True)
class _MonthContext:
    month_row: PayrollMonth | None
    attendance: read_contract.AttendanceMonthOverview
    latest_run: PayrollCalcRun | None
    success_run: PayrollCalcRun | None
    snapshot: PayrollMonthSnapshot | None
    active_batch: PayrollImportBatch | None


def _month_start(month: date) -> date:
    return month.replace(day=1)


def _latest_run(session: Session, month_id: uuid.UUID) -> PayrollCalcRun | None:
    return session.exec(
        select(PayrollCalcRun)
        .where(col(PayrollCalcRun.payroll_month_id) == month_id)
        .order_by(
            col(PayrollCalcRun.started_at).desc(),
            col(PayrollCalcRun.id).desc(),
        )
    ).first()


def _active_batch(
    session: Session, *, company_id: uuid.UUID, month: date
) -> PayrollImportBatch | None:
    return session.exec(
        select(PayrollImportBatch).where(
            col(PayrollImportBatch.company_id) == company_id,
            col(PayrollImportBatch.month) == _month_start(month),
            col(PayrollImportBatch.status) == PayrollImportBatchStatus.COMMITTED,
        )
    ).first()


def _load_context(
    session: Session,
    *,
    company_id: uuid.UUID,
    month: date,
    month_row: PayrollMonth | None,
) -> _MonthContext:
    overview = read_contract.read_attendance_month_overview(
        session, company_id=company_id, month=month
    )
    latest_run = _latest_run(session, month_row.id) if month_row is not None else None
    success_run = (
        context.last_successful_run(session, month_row.id)
        if month_row is not None
        else None
    )
    snapshot = (
        snapshot_service.latest_snapshot(session, month_row.id)
        if month_row is not None
        else None
    )
    return _MonthContext(
        month_row=month_row,
        attendance=overview,
        latest_run=latest_run,
        success_run=success_run,
        snapshot=snapshot,
        active_batch=_active_batch(session, company_id=company_id, month=month),
    )


def _summary(raw: dict[str, Any] | None) -> CalcRunSummaryPublic | None:
    if raw is None:
        return None
    return CalcRunSummaryPublic.model_validate(raw)


def _run_brief(run: PayrollCalcRun) -> PayrollCalcRunBriefPublic:
    return PayrollCalcRunBriefPublic(
        id=run.id,
        trigger=run.trigger,
        status=run.status,
        config_snapshot_version=run.config_snapshot_version,
        input_version=run.input_version,
        started_at=run.started_at,
        finished_at=run.finished_at,
        triggered_by_name=run.triggered_by_name,
        error_code=run.error_code,
        error_message=run.error_message,
        summary=_summary(run.summary),
    )


def _run_public(
    run: PayrollCalcRun,
    *,
    company_id: uuid.UUID,
    month: date,
    include_snapshot: bool,
) -> PayrollCalcRunPublic:
    return PayrollCalcRunPublic(
        id=run.id,
        company_id=company_id,
        payroll_month_id=run.payroll_month_id,
        month=_month_start(month).strftime("%Y-%m"),
        trigger=run.trigger,
        status=run.status,
        config_snapshot_version=run.config_snapshot_version,
        input_version=run.input_version,
        attendance=PayrollAttendanceSourcePublic(
            attendance_month_id=run.attendance_month_id,
            attendance_snapshot_id=run.attendance_snapshot_id,
            attendance_snapshot_version=run.attendance_snapshot_version,
            attendance_calc_run_id=run.attendance_calc_run_id,
            calc_version=run.calc_version,
            rules_version=run.rules_version,
            locked_at=run.attendance_locked_at,
        ),
        started_at=run.started_at,
        finished_at=run.finished_at,
        triggered_by=run.triggered_by,
        triggered_by_name=run.triggered_by_name,
        error_code=run.error_code,
        error_message=run.error_message,
        summary=_summary(run.summary),
        config_snapshot=run.config_snapshot if include_snapshot else None,
        input_snapshot=run.input_snapshot if include_snapshot else None,
    )


def _batch_public(batch: PayrollImportBatch) -> PayrollMonthBatchPublic:
    return PayrollMonthBatchPublic(
        id=batch.id,
        status=batch.status,
        source=batch.source,
        file_name=batch.file_name,
        source_rows=batch.source_rows,
        valid_records=batch.valid_records,
        error_records=batch.error_records,
        warning_records=batch.warning_records,
        committed_at=batch.committed_at,
        operator_name=batch.operator_name,
    )


def _attendance_status(
    overview: read_contract.AttendanceMonthOverview,
    success_run: PayrollCalcRun | None,
) -> AttendanceStatus:
    if success_run is None:
        return "not_calculated"
    if overview.attendance_month_id is None:
        return "missing"
    if overview.status is not None and overview.status.value != "locked":
        return "unlocked"
    if overview.snapshot_id is None or overview.calc_run_id is None:
        return "changed"
    if (
        success_run.attendance_snapshot_id != overview.snapshot_id
        or success_run.attendance_calc_run_id != overview.calc_run_id
        or success_run.attendance_snapshot_version != overview.snapshot_version
    ):
        return "changed"
    return "fresh"


def _attendance_month_state(
    overview: read_contract.AttendanceMonthOverview,
) -> AttendanceMonthState:
    if overview.attendance_month_id is None:
        return "missing"
    if overview.status is None or overview.status.value != "locked":
        return "unlocked"
    return "locked"


def _scoped_ids(
    session: Session, *, company_id: uuid.UUID, month: date
) -> set[uuid.UUID]:
    return {
        employee.id
        for employee in import_columns.scoped_employees(
            session, company_id=company_id, month=month
        )
    }


def _input_stale(month_row: PayrollMonth, success_run: PayrollCalcRun | None) -> bool:
    if success_run is None:
        return False
    return month_row.input_version != success_run.input_version


def _scope_stale(
    session: Session,
    *,
    month_row: PayrollMonth,
    month: date,
    success_run: PayrollCalcRun | None,
) -> bool:
    if success_run is None:
        return False
    recorded = success_run.input_snapshot.get("employee_ids")
    if not isinstance(recorded, list):
        return True
    recorded_ids = {str(employee_id) for employee_id in recorded}
    current = _scoped_ids(session, company_id=month_row.company_id, month=month)
    return recorded_ids != {str(employee_id) for employee_id in current}


@dataclass(frozen=True)
class _Freshness:
    input_stale: bool
    attendance_status: AttendanceStatus
    scope_stale: bool


def _freshness(
    session: Session,
    *,
    month_row: PayrollMonth | None,
    month: date,
    ctx: _MonthContext,
) -> _Freshness:
    attendance_status = _attendance_status(ctx.attendance, ctx.success_run)
    if month_row is None:
        return _Freshness(
            input_stale=False,
            attendance_status=attendance_status,
            scope_stale=False,
        )
    return _Freshness(
        input_stale=_input_stale(month_row, ctx.success_run),
        attendance_status=attendance_status,
        scope_stale=_scope_stale(
            session,
            month_row=month_row,
            month=month,
            success_run=ctx.success_run,
        ),
    )


def _is_historical(
    month_row: PayrollMonth, snapshot: PayrollMonthSnapshot | None
) -> bool:
    """Historical = before the current Shanghai month or ever paid (8.4)."""
    return month_row.month < current_payroll_month() or snapshot is not None


def _needs_recalc(
    *,
    month_row: PayrollMonth,
    historical: bool,
    freshness: _Freshness,
) -> bool:
    if month_row.status is PayrollMonthStatus.PAID:
        return False
    if month_row.status not in (
        PayrollMonthStatus.CALCULATED,
        PayrollMonthStatus.CONFIRMED,
    ):
        return False
    return (
        freshness.input_stale
        or freshness.attendance_status != "fresh"
        or freshness.scope_stale
        or (not historical and month_row.config_stale)
    )


def _month_public(
    session: Session,
    *,
    company_id: uuid.UUID,
    month: date,
    month_row: PayrollMonth | None,
    ctx: _MonthContext | None = None,
) -> PayrollMonthPublic:
    ctx = ctx or _load_context(
        session, company_id=company_id, month=month, month_row=month_row
    )
    month_start = _month_start(month)
    historical = month_row is not None and _is_historical(month_row, ctx.snapshot)
    freshness = _freshness(session, month_row=month_row, month=month_start, ctx=ctx)
    result_count = (
        session.exec(
            select(func.count())
            .select_from(PayrollResult)
            .where(col(PayrollResult.payroll_month_id) == month_row.id)
        ).one()
        if month_row is not None
        else 0
    )
    success_summary = (
        ctx.success_run.summary if ctx.success_run is not None else None
    ) or {}
    employee_count = _int_summary(success_summary, "employee_count")
    negative_net_count = _int_summary(success_summary, "negative_net_count")

    return PayrollMonthPublic(
        company_id=company_id,
        month=month_start.strftime("%Y-%m"),
        exists=month_row is not None,
        status=(
            month_row.status if month_row is not None else PayrollMonthStatus.DRAFT
        ),
        input_version=month_row.input_version if month_row is not None else 0,
        config_stale=(
            month_row.config_stale
            if month_row is not None and not historical
            else False
        ),
        config_stale_detail=(
            month_row.config_stale_detail
            if month_row is not None and not historical
            else None
        ),
        calculated_at=month_row.calculated_at if month_row is not None else None,
        confirmed_at=month_row.confirmed_at if month_row is not None else None,
        paid_at=month_row.paid_at if month_row is not None else None,
        unlock_reason=month_row.unlock_reason if month_row is not None else None,
        created_at=month_row.created_at if month_row is not None else None,
        updated_at=month_row.updated_at if month_row is not None else None,
        latest_calc_run=_run_brief(ctx.latest_run) if ctx.latest_run else None,
        latest_success_run=(_run_brief(ctx.success_run) if ctx.success_run else None),
        latest_snapshot=(
            snapshot_service.snapshot_brief(ctx.snapshot)
            if ctx.snapshot is not None
            else None
        ),
        active_batch=(
            _batch_public(ctx.active_batch) if ctx.active_batch is not None else None
        ),
        counts=PayrollMonthCountsPublic(
            employee_count=employee_count,
            result_count=result_count,
            negative_net_count=negative_net_count,
        ),
        input_stale=freshness.input_stale,
        attendance_status=freshness.attendance_status,
        attendance_month_state=_attendance_month_state(ctx.attendance),
        attendance_month_id=ctx.attendance.attendance_month_id,
        attendance_snapshot_version=ctx.attendance.snapshot_version,
        attendance_locked_at=ctx.attendance.locked_at,
        scope_stale=freshness.scope_stale,
        needs_recalc=(
            _needs_recalc(
                month_row=month_row,
                historical=historical,
                freshness=freshness,
            )
            if month_row is not None
            else False
        ),
        latest_run_failed=(
            ctx.latest_run is not None
            and ctx.latest_run.status is PayrollCalcRunStatus.FAILED
        ),
        has_paid_snapshot=ctx.snapshot is not None,
    )


def _int_summary(summary: dict[str, Any], key: str) -> int:
    value = summary.get(key)
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def list_months(
    session: Session, *, company_id: uuid.UUID, year: int | None
) -> PayrollMonthsPublic:
    """List existing month rows only; browsing never creates a row."""
    get_company_or_404(session, company_id)
    statement = select(PayrollMonth).where(col(PayrollMonth.company_id) == company_id)
    if year is not None:
        statement = statement.where(
            col(PayrollMonth.month) >= date(year, 1, 1),
            col(PayrollMonth.month) < date(year + 1, 1, 1),
        )
    rows = list(
        session.exec(
            statement.order_by(
                col(PayrollMonth.month).desc(),
                col(PayrollMonth.id).desc(),
            )
        ).all()
    )
    return PayrollMonthsPublic(
        data=[
            _month_public(
                session,
                company_id=company_id,
                month=row.month,
                month_row=row,
            )
            for row in rows
        ],
        count=len(rows),
    )


def get_month(
    session: Session, *, company_id: uuid.UUID, month: date
) -> PayrollMonthPublic:
    """Return a month or a synthetic draft without writing the row."""
    get_company_or_404(session, company_id)
    month_start = _month_start(month)
    month_row = month_state.existing_month(session, company_id, month_start)
    return _month_public(
        session,
        company_id=company_id,
        month=month_start,
        month_row=month_row,
    )


def calculate_month(
    session: Session,
    *,
    company_id: uuid.UUID,
    month: date,
    actor: User | None,
    refresh_attendance: bool,
) -> PayrollCalcRunPublic:
    """Run the C1 calculation adapter and return its run."""
    month_start = _month_start(month)
    run = runner.calculate_month(
        session,
        company_id=company_id,
        month=month_start,
        actor=actor,
        refresh_attendance=refresh_attendance,
    )
    return _run_public(
        run,
        company_id=company_id,
        month=month_start,
        include_snapshot=False,
    )


def _check(
    code: str,
    status: ChecklistCheckStatus,
    message: str,
    *,
    count: int = 0,
    blockers: list[Blocker] | None = None,
    blocker_count: int | None = None,
) -> PayrollChecklistItemPublic:
    return PayrollChecklistItemPublic(
        code=code,
        label=CHECK_LABELS[code],
        status=status,
        message=message,
        count=count,
        blockers=blockers or [],
        blocker_count=blocker_count if blocker_count is not None else count,
    )


def _employee_blockers(
    employees: list[Any],
) -> tuple[int, list[Blocker]]:
    return len(employees), [
        Blocker(
            type="employee",
            id=employee.id,
            code=employee.employee_no,
            label=f"{employee.employee_no} {employee.name}",
        )
        for employee in employees[:MAX_CHECKLIST_ENTRIES]
    ]


def _scheme_blockers(
    schemes: list[tuple[uuid.UUID, str, str]],
) -> tuple[int, list[Blocker]]:
    return len(schemes), [
        Blocker(
            type="calc_scheme",
            id=scheme_id,
            code=code,
            label=f"{code} {name}",
        )
        for scheme_id, code, name in schemes[:MAX_CHECKLIST_ENTRIES]
    ]


def _config_stale_message(month_row: PayrollMonth) -> str:
    detail = month_row.config_stale_detail or {}
    entity_type = detail.get("entity_type")
    if isinstance(entity_type, str):
        label = CONFIG_ENTITY_LABELS.get(entity_type, "薪资配置")
        return f"{label}在核算后已更新，可重新核算以采用最新配置"
    if detail.get("reason") == "config_changed_during_calculation":
        return "核算期间配置发生了变化，可重新核算以采用最新配置"
    return "配置在核算后已更新，可重新核算以采用最新配置"


def _run_warnings(
    success_run: PayrollCalcRun | None,
) -> list[PayrollChecklistWarningPublic]:
    if success_run is None or not isinstance(success_run.summary, dict):
        return []
    raw = success_run.summary.get("warnings")
    if not isinstance(raw, list):
        return []
    warnings: list[PayrollChecklistWarningPublic] = []
    for item in raw[:MAX_CHECKLIST_ENTRIES]:
        if not isinstance(item, dict):
            continue
        code = item.get("code")
        message = item.get("message")
        if not isinstance(code, str) or not isinstance(message, str):
            continue
        warnings.append(
            PayrollChecklistWarningPublic(
                code=code,
                message=message,
                count=1,
                employee_id=_uuid_or_none(item.get("employee_id")),
                employee_no=_text_or_none(item.get("employee_no")),
                employee_name=_text_or_none(item.get("employee_name")),
                field_key=_text_or_none(item.get("field_key")),
            )
        )
    return warnings


def _uuid_or_none(value: Any) -> uuid.UUID | None:
    if value is None:
        return None
    try:
        return uuid.UUID(str(value))
    except ValueError:
        return None


def _text_or_none(value: Any) -> str | None:
    return value if isinstance(value, str) else None


def checklist(
    session: Session, *, company_id: uuid.UUID, month: date
) -> PayrollChecklistPublic:
    """Check calculation prerequisites and confirmation/payment gates."""
    get_company_or_404(session, company_id)
    month_start = _month_start(month)
    month_row = month_state.existing_month(session, company_id, month_start)
    ctx = _load_context(
        session, company_id=company_id, month=month_start, month_row=month_row
    )
    scoped = import_columns.scoped_employees(
        session, company_id=company_id, month=month_start
    )
    if month_row is not None:
        config, historical = context.resolve_config_for_run(
            session, company_id=company_id, month_row=month_row
        )
    else:
        config = context.resolve_latest_config(session, company_id=company_id)
        historical = False
    unconfigured, inactive, formula_errors = _configuration_problems(config, scoped)
    missing_summaries = [
        employee for employee in scoped if employee.id not in ctx.attendance.summaries
    ]
    inconsistent_summaries = [
        employee
        for employee in scoped
        if employee.id in ctx.attendance.inconsistent_employee_ids
    ]
    freshness = _freshness(session, month_row=month_row, month=month_start, ctx=ctx)
    success_summary = (
        ctx.success_run.summary if ctx.success_run is not None else None
    ) or {}
    negative_net_count = _int_summary(success_summary, "negative_net_count")
    locked = (
        ctx.attendance.attendance_month_id is not None
        and ctx.attendance.status is not None
        and ctx.attendance.status.value == "locked"
    )

    checks: list[PayrollChecklistItemPublic] = []
    warnings: list[PayrollChecklistWarningPublic] = []

    status = month_row.status if month_row is not None else PayrollMonthStatus.DRAFT
    if status is PayrollMonthStatus.CONFIRMED:
        checks.append(
            _check(
                "month_state",
                "warn",
                "薪资月已确认；重算前需先取消确认",
            )
        )
    elif status is PayrollMonthStatus.PAID:
        checks.append(
            _check(
                "month_state",
                "warn",
                "薪资月已发放；重算前需先解锁并取消确认",
            )
        )
    else:
        checks.append(_check("month_state", "pass", "薪资月可核算"))

    if scoped:
        checks.append(
            _check(
                "employees_in_scope",
                "pass",
                f"本月有 {len(scoped)} 名员工在核算范围内",
                count=len(scoped),
            )
        )
    else:
        checks.append(
            _check(
                "employees_in_scope",
                "block",
                "本月没有可核算的员工",
            )
        )

    if ctx.attendance.attendance_month_id is None:
        checks.append(
            _check(
                "attendance_locked",
                "block",
                "考勤月不存在，无法核算",
                count=0,
            )
        )
    elif not locked:
        checks.append(
            _check(
                "attendance_locked",
                "block",
                "考勤月未锁定，无法核算",
                count=0,
            )
        )
    else:
        checks.append(_check("attendance_locked", "pass", "考勤月已锁定"))

    if locked:
        if missing_summaries:
            count, blockers = _employee_blockers(missing_summaries)
            checks.append(
                _check(
                    "attendance_summary_complete",
                    "block",
                    f"有 {count} 名员工缺少考勤月汇总",
                    count=count,
                    blockers=blockers,
                )
            )
        else:
            checks.append(
                _check(
                    "attendance_summary_complete",
                    "pass",
                    "每名员工都有考勤月汇总",
                    count=len(scoped),
                )
            )
    else:
        checks.append(
            _check(
                "attendance_summary_complete",
                "pass",
                "考勤锁定后校验月汇总",
            )
        )

    if locked:
        if ctx.attendance.snapshot_id is None or ctx.attendance.calc_run_id is None:
            checks.append(
                _check(
                    "attendance_source_consistent",
                    "block",
                    "考勤月缺少锁定快照",
                )
            )
        elif inconsistent_summaries:
            count, blockers = _employee_blockers(inconsistent_summaries)
            checks.append(
                _check(
                    "attendance_source_consistent",
                    "block",
                    f"有 {count} 名员工的考勤汇总与锁定快照不一致",
                    count=count,
                    blockers=blockers,
                )
            )
        else:
            checks.append(
                _check(
                    "attendance_source_consistent",
                    "pass",
                    "考勤月汇总与锁定快照一致",
                    count=len(scoped),
                )
            )
    else:
        checks.append(
            _check(
                "attendance_source_consistent",
                "pass",
                "考勤锁定后校验来源一致性",
            )
        )

    if unconfigured:
        count, blockers = _employee_blockers(unconfigured)
        checks.append(
            _check(
                "position_configured",
                "block",
                f"有 {count} 名员工的岗位未装配薪资",
                count=count,
                blockers=blockers,
            )
        )
    else:
        checks.append(
            _check(
                "position_configured",
                "pass",
                "所有岗位均已装配薪资",
                count=len(scoped),
            )
        )

    if inactive:
        count, blockers = _employee_blockers(inactive)
        checks.append(
            _check(
                "config_active",
                "block",
                f"有 {count} 名员工的岗位装配引用了已停用的配置",
                count=count,
                blockers=blockers,
            )
        )
    else:
        checks.append(_check("config_active", "pass", "引用的配置均已启用"))

    if formula_errors:
        count, blockers = _scheme_blockers(formula_errors)
        checks.append(
            _check(
                "formulas_valid",
                "block",
                f"有 {count} 个计算方案的公式未通过校验",
                count=count,
                blockers=blockers,
            )
        )
    else:
        checks.append(_check("formulas_valid", "pass", "计算方案公式有效"))

    latest = ctx.latest_run
    if latest is None:
        checks.append(_check("latest_run_succeeded", "pass", "尚未核算", count=0))
    elif latest.status is PayrollCalcRunStatus.SUCCEEDED:
        checks.append(
            _check(
                "latest_run_succeeded",
                "pass",
                "最近一次核算批次成功",
                count=1,
            )
        )
    else:
        checks.append(
            _check(
                "latest_run_succeeded",
                "block",
                latest.error_message or "最近一次核算批次失败，请重新核算",
                count=1,
            )
        )

    if ctx.success_run is None:
        checks.append(_check("input_fresh", "pass", "尚未核算"))
        checks.append(_check("attendance_fresh", "pass", "尚未核算"))
        checks.append(_check("scope_fresh", "pass", "尚未核算"))
    else:
        if freshness.input_stale:
            checks.append(
                _check(
                    "input_fresh",
                    "block",
                    "薪资输入在核算后已变更，请重新核算",
                )
            )
        else:
            checks.append(_check("input_fresh", "pass", "输入版本与最近成功核算一致"))
        if freshness.attendance_status == "fresh":
            checks.append(_check("attendance_fresh", "pass", "考勤锁定快照与核算一致"))
        else:
            checks.append(
                _check(
                    "attendance_fresh",
                    "block",
                    GATE_ATTENDANCE_MESSAGES.get(
                        freshness.attendance_status,
                        ATTENDANCE_STATUS_MESSAGES[freshness.attendance_status],
                    ),
                )
            )
        if freshness.scope_stale:
            checks.append(
                _check(
                    "scope_fresh",
                    "block",
                    "核算员工范围已变化，请重新核算",
                )
            )
        else:
            checks.append(_check("scope_fresh", "pass", "核算员工范围未变化"))

    if historical and ctx.success_run is not None:
        checks.append(
            _check(
                "config_stale",
                "pass",
                "历史月份沿用最近成功批次的配置快照",
            )
        )
    elif historical:
        checks.append(
            _check(
                "config_stale",
                "pass",
                "历史月份首次核算使用当前配置",
            )
        )
    elif month_row is not None and month_row.config_stale:
        message = _config_stale_message(month_row)
        checks.append(_check("config_stale", "warn", message))
        warnings.append(
            PayrollChecklistWarningPublic(code="config_stale", message=message, count=1)
        )
    else:
        checks.append(_check("config_stale", "pass", "配置未发生变化"))

    if negative_net_count > 0:
        message = f"有 {negative_net_count} 名员工的实发为负数"
        checks.append(_check("negative_net", "warn", message, count=negative_net_count))
        warnings.append(
            PayrollChecklistWarningPublic(
                code="negative_net", message=message, count=negative_net_count
            )
        )
    else:
        checks.append(_check("negative_net", "pass", "没有负实发员工"))

    warnings.extend(_run_warnings(ctx.success_run))

    calculation_blocked = any(
        check.status == "block" and check.code in CALCULATION_BLOCKING_CHECKS
        for check in checks
    )
    can_calculate = (
        status in (PayrollMonthStatus.DRAFT, PayrollMonthStatus.CALCULATED)
        and not calculation_blocked
    )
    gates_pass = (
        ctx.latest_run is not None
        and ctx.latest_run.status is PayrollCalcRunStatus.SUCCEEDED
        and not freshness.input_stale
        and freshness.attendance_status == "fresh"
        and not freshness.scope_stale
    )
    can_confirm = status is PayrollMonthStatus.CALCULATED and gates_pass
    can_pay = status is PayrollMonthStatus.CONFIRMED and gates_pass

    return PayrollChecklistPublic(
        company_id=company_id,
        month=month_start.strftime("%Y-%m"),
        exists=month_row is not None,
        status=status,
        can_calculate=can_calculate,
        can_confirm=can_confirm,
        can_pay=can_pay,
        checks=checks,
        warnings=warnings,
    )


def _configuration_problems(
    config: ConfigContract, scoped: list[Any]
) -> tuple[list[Any], list[Any], list[tuple[uuid.UUID, str, str]]]:
    """Return employees blocked by assembly/config plus failing schemes."""
    unconfigured: list[Any] = []
    inactive: list[Any] = []
    for employee in scoped:
        position = config.positions.get(employee.position_id)
        scheme = (
            config.schemes.get(position.calc_scheme_id)
            if position is not None
            else None
        )
        if position is None or scheme is None or position.composition.version_no < 1:
            unconfigured.append(employee)
            continue
        if not (
            position.composition.is_active
            and position.workday.is_active
            and scheme.is_active
        ):
            inactive.append(employee)

    used_scheme_ids = {
        position.calc_scheme_id for position in config.positions.values()
    }
    failing: dict[uuid.UUID, tuple[uuid.UUID, str, str]] = {}
    for scheme in config.schemes.values():
        if scheme.id not in used_scheme_ids:
            continue
        try:
            prepare_scheme(config.catalog, scheme.overrides)
        except FormulaError:
            failing[scheme.id] = (scheme.id, scheme.calc_code, scheme.calc_name)
    return unconfigured, inactive, list(failing.values())


def _locked_month(
    session: Session, *, company_id: uuid.UUID, month: date
) -> PayrollMonth:
    month_row = month_state.existing_month(session, company_id, month, for_update=True)
    if month_row is None:
        raise DomainError(
            PayrollErrorCode.MONTH_NOT_CALCULATED,
            PAYROLL_ERROR_MESSAGES[PayrollErrorCode.MONTH_NOT_CALCULATED],
        )
    return month_row


def _guard_confirmation_gates(
    session: Session, *, month_row: PayrollMonth
) -> PayrollCalcRun:
    latest = _latest_run(session, month_row.id)
    if latest is None:
        raise DomainError(
            PayrollErrorCode.MONTH_NOT_CALCULATED,
            PAYROLL_ERROR_MESSAGES[PayrollErrorCode.MONTH_NOT_CALCULATED],
        )
    if latest.status is not PayrollCalcRunStatus.SUCCEEDED:
        raise DomainError(
            PayrollErrorCode.LATEST_RUN_FAILED,
            PAYROLL_ERROR_MESSAGES[PayrollErrorCode.LATEST_RUN_FAILED],
        )
    if month_row.input_version != latest.input_version:
        raise DomainError(
            PayrollErrorCode.INPUT_STALE,
            PAYROLL_ERROR_MESSAGES[PayrollErrorCode.INPUT_STALE],
        )
    overview = read_contract.read_attendance_month_overview(
        session, company_id=month_row.company_id, month=month_row.month
    )
    attendance_status = _attendance_status(overview, latest)
    if attendance_status != "fresh":
        raise DomainError(
            PayrollErrorCode.ATTENDANCE_SOURCE_STALE,
            GATE_ATTENDANCE_MESSAGES[attendance_status],
        )
    if _scope_stale(
        session,
        month_row=month_row,
        month=month_row.month,
        success_run=latest,
    ):
        raise DomainError(
            PayrollErrorCode.SCOPE_STALE,
            PAYROLL_ERROR_MESSAGES[PayrollErrorCode.SCOPE_STALE],
        )
    return latest


def _append_event(
    session: Session,
    *,
    month_row: PayrollMonth,
    event: PayrollMonthEventType,
    from_status: PayrollMonthStatus,
    to_status: PayrollMonthStatus,
    actor: User | None,
    created_at: datetime,
    calc_run_id: uuid.UUID | None = None,
    snapshot_id: uuid.UUID | None = None,
    reason: str | None = None,
) -> PayrollMonthEvent:
    row = PayrollMonthEvent(
        payroll_month_id=month_row.id,
        event=event,
        from_status=from_status.value,
        to_status=to_status.value,
        calc_run_id=calc_run_id,
        snapshot_id=snapshot_id,
        reason=reason,
        operator_id=actor.id if actor is not None else None,
        operator_name=user_display_name(actor) if actor is not None else None,
        created_at=created_at,
    )
    session.add(row)
    return row


def _require_status(month_row: PayrollMonth, required: PayrollMonthStatus) -> None:
    """Reject a transition from any status other than ``required``."""
    if month_row.status is PayrollMonthStatus.PAID:
        raise DomainError(
            PayrollErrorCode.MONTH_PAID,
            PAYROLL_ERROR_MESSAGES[PayrollErrorCode.MONTH_PAID],
        )
    if month_row.status is PayrollMonthStatus.DRAFT:
        raise DomainError(
            PayrollErrorCode.MONTH_NOT_CALCULATED,
            PAYROLL_ERROR_MESSAGES[PayrollErrorCode.MONTH_NOT_CALCULATED],
        )
    if month_row.status is not required:
        raise DomainError(
            PayrollErrorCode.INVALID_MONTH_TRANSITION,
            PAYROLL_ERROR_MESSAGES[PayrollErrorCode.INVALID_MONTH_TRANSITION],
        )


def confirm_month(
    session: Session,
    *,
    company_id: uuid.UUID,
    month: date,
    actor: User | None,
) -> PayrollMonthPublic:
    """Confirm a successfully calculated month after the freshness gates."""
    get_company_or_404(session, company_id)
    month_start = _month_start(month)
    with month_state.calculation_lock(session, company_id, month_start):
        month_row = _locked_month(session, company_id=company_id, month=month_start)
        _require_status(month_row, PayrollMonthStatus.CALCULATED)
        latest = _guard_confirmation_gates(session, month_row=month_row)
        now = get_datetime_utc()
        month_row.status = PayrollMonthStatus.CONFIRMED
        month_row.confirmed_at = now
        month_row.updated_at = now
        session.add(month_row)
        _append_event(
            session,
            month_row=month_row,
            event=PayrollMonthEventType.CONFIRMED,
            from_status=PayrollMonthStatus.CALCULATED,
            to_status=PayrollMonthStatus.CONFIRMED,
            actor=actor,
            created_at=now,
            calc_run_id=latest.id,
        )
        session.commit()
    return _month_public(
        session, company_id=company_id, month=month_start, month_row=month_row
    )


def unconfirm_month(
    session: Session,
    *,
    company_id: uuid.UUID,
    month: date,
    actor: User | None,
) -> PayrollMonthPublic:
    """Return a confirmed month to calculated without touching results."""
    get_company_or_404(session, company_id)
    month_start = _month_start(month)
    with month_state.calculation_lock(session, company_id, month_start):
        month_row = _locked_month(session, company_id=company_id, month=month_start)
        _require_status(month_row, PayrollMonthStatus.CONFIRMED)
        latest = context.last_successful_run(session, month_row.id)
        now = get_datetime_utc()
        month_row.status = PayrollMonthStatus.CALCULATED
        month_row.confirmed_at = None
        month_row.updated_at = now
        session.add(month_row)
        _append_event(
            session,
            month_row=month_row,
            event=PayrollMonthEventType.UNCONFIRMED,
            from_status=PayrollMonthStatus.CONFIRMED,
            to_status=PayrollMonthStatus.CALCULATED,
            actor=actor,
            created_at=now,
            calc_run_id=latest.id if latest is not None else None,
        )
        session.commit()
    return _month_public(
        session, company_id=company_id, month=month_start, month_row=month_row
    )


def pay_month(
    session: Session,
    *,
    company_id: uuid.UUID,
    month: date,
    actor: User,
) -> PayrollMonthPublic:
    """Pay a confirmed month, appending a self-contained snapshot version."""
    get_company_or_404(session, company_id)
    month_start = _month_start(month)
    with month_state.calculation_lock(session, company_id, month_start):
        month_row = _locked_month(session, company_id=company_id, month=month_start)
        _require_status(month_row, PayrollMonthStatus.CONFIRMED)
        latest = _guard_confirmation_gates(session, month_row=month_row)
        now = get_datetime_utc()
        payload = snapshot_service.build_payload(
            session,
            month_row=month_row,
            calc_run=latest,
            paid_at=now,
            paid_by=actor.id,
            paid_by_name=user_display_name(actor),
        )
        version = (
            session.exec(
                select(func.max(PayrollMonthSnapshot.version)).where(
                    col(PayrollMonthSnapshot.payroll_month_id) == month_row.id
                )
            ).one()
            or 0
        ) + 1
        snapshot = PayrollMonthSnapshot(
            payroll_month_id=month_row.id,
            calc_run_id=latest.id,
            version=version,
            paid_at=now,
            paid_by=actor.id,
            paid_by_name=user_display_name(actor),
            payload=payload,
        )
        session.add(snapshot)
        session.flush()
        month_row.status = PayrollMonthStatus.PAID
        month_row.paid_at = now
        month_row.updated_at = now
        session.add(month_row)
        _append_event(
            session,
            month_row=month_row,
            event=PayrollMonthEventType.PAID,
            from_status=PayrollMonthStatus.CONFIRMED,
            to_status=PayrollMonthStatus.PAID,
            actor=actor,
            created_at=now,
            calc_run_id=latest.id,
            snapshot_id=snapshot.id,
        )
        session.commit()
    return _month_public(
        session, company_id=company_id, month=month_start, month_row=month_row
    )


def unlock_month(
    session: Session,
    *,
    company_id: uuid.UUID,
    month: date,
    payload: PayrollMonthUnlock,
    actor: User | None,
) -> PayrollMonthPublic:
    """Unlock a paid month back to confirmed, retaining every snapshot."""
    get_company_or_404(session, company_id)
    month_start = _month_start(month)
    with month_state.calculation_lock(session, company_id, month_start):
        month_row = _locked_month(session, company_id=company_id, month=month_start)
        if month_row.status is not PayrollMonthStatus.PAID:
            raise DomainError(
                PayrollErrorCode.INVALID_MONTH_TRANSITION,
                PAYROLL_ERROR_MESSAGES[PayrollErrorCode.INVALID_MONTH_TRANSITION],
            )
        latest = context.last_successful_run(session, month_row.id)
        snapshot = snapshot_service.latest_snapshot(session, month_row.id)
        now = get_datetime_utc()
        month_row.status = PayrollMonthStatus.CONFIRMED
        month_row.paid_at = None
        month_row.confirmed_at = now
        month_row.unlock_reason = payload.reason
        month_row.updated_at = now
        session.add(month_row)
        _append_event(
            session,
            month_row=month_row,
            event=PayrollMonthEventType.UNLOCKED,
            from_status=PayrollMonthStatus.PAID,
            to_status=PayrollMonthStatus.CONFIRMED,
            actor=actor,
            created_at=now,
            calc_run_id=latest.id if latest is not None else None,
            snapshot_id=snapshot.id if snapshot is not None else None,
            reason=payload.reason,
        )
        session.commit()
    return _month_public(
        session, company_id=company_id, month=month_start, month_row=month_row
    )


def delete_month(session: Session, *, company_id: uuid.UUID, month: date) -> Message:
    """Delete only an empty draft: no success, no snapshot, no committed batch."""
    get_company_or_404(session, company_id)
    month_start = _month_start(month)
    with month_state.calculation_lock(session, company_id, month_start):
        month_row = month_state.existing_month(
            session, company_id, month_start, for_update=True
        )
        if month_row is None:
            raise DomainError(PayrollErrorCode.NOT_FOUND, NOT_FOUND_MESSAGE)
        if month_row.status is not PayrollMonthStatus.DRAFT:
            raise DomainError(
                PayrollErrorCode.MONTH_NOT_EMPTY,
                PAYROLL_ERROR_MESSAGES[PayrollErrorCode.MONTH_NOT_EMPTY],
            )
        if context.last_successful_run(session, month_row.id) is not None:
            raise DomainError(
                PayrollErrorCode.MONTH_NOT_EMPTY,
                PAYROLL_ERROR_MESSAGES[PayrollErrorCode.MONTH_NOT_EMPTY],
            )
        if snapshot_service.latest_snapshot(session, month_row.id) is not None:
            raise DomainError(
                PayrollErrorCode.MONTH_NOT_EMPTY,
                PAYROLL_ERROR_MESSAGES[PayrollErrorCode.MONTH_NOT_EMPTY],
            )
        if _active_batch(session, company_id=company_id, month=month_start) is not None:
            raise DomainError(
                PayrollErrorCode.MONTH_NOT_EMPTY,
                PAYROLL_ERROR_MESSAGES[PayrollErrorCode.MONTH_NOT_EMPTY],
            )
        session.delete(month_row)
        session.commit()
    return Message(message="薪资月份已删除")


def recalculate_all(
    session: Session, *, company_id: uuid.UUID, actor: User | None
) -> RecalcAllPublic:
    """Recalculate every eligible month independently (spec 8.9).

    Drafts are first calculations or retries after a failed first run;
    calculated months are included when derived staleness or a failed latest
    run means their current results cannot be confirmed. Confirmed and paid
    months are skipped with a hint.
    """
    get_company_or_404(session, company_id)
    rows = list(
        session.exec(
            select(PayrollMonth)
            .where(col(PayrollMonth.company_id) == company_id)
            .order_by(
                col(PayrollMonth.month).asc(),
                col(PayrollMonth.id).asc(),
            )
        ).all()
    )
    outcomes: list[RecalcAllMonthPublic] = []
    for month_row in rows:
        month_label = month_row.month.strftime("%Y-%m")
        try:
            if month_row.status is PayrollMonthStatus.CONFIRMED:
                outcomes.append(
                    RecalcAllMonthPublic(
                        month=month_label,
                        outcome="skipped",
                        message="已确认月份不参与全部重算",
                        hint="请先取消确认",
                    )
                )
                continue
            if month_row.status is PayrollMonthStatus.PAID:
                outcomes.append(
                    RecalcAllMonthPublic(
                        month=month_label,
                        outcome="skipped",
                        message="已发放月份不能重算",
                        hint="如需修改请先解锁并取消确认",
                    )
                )
                continue
            if month_row.status is PayrollMonthStatus.CALCULATED:
                public = _month_public(
                    session,
                    company_id=company_id,
                    month=month_row.month,
                    month_row=month_row,
                )
                # A failed latest run leaves the current results intact but
                # blocks confirmation until a new successful run exists.
                if not public.needs_recalc and not public.latest_run_failed:
                    outcomes.append(
                        RecalcAllMonthPublic(
                            month=month_label,
                            outcome="skipped",
                            message="输入、考勤、范围与配置均未变化",
                            hint="无需重算",
                        )
                    )
                    continue
            run = runner.calculate_month(
                session,
                company_id=company_id,
                month=month_row.month,
                actor=actor,
            )
            outcomes.append(
                RecalcAllMonthPublic(
                    month=month_label,
                    outcome="recalculated",
                    run_id=run.id,
                )
            )
        except DomainError as error:
            session.rollback()
            outcomes.append(
                RecalcAllMonthPublic(
                    month=month_label,
                    outcome="failed",
                    run_id=error.calc_run_id,
                    error_code=str(error.code),
                    message=error.message,
                )
            )
        except Exception:
            # One month must never abort the others (spec 8.9).
            session.rollback()
            logger.exception(
                "unexpected payroll recalculation failure for %s", month_label
            )
            outcomes.append(
                RecalcAllMonthPublic(
                    month=month_label,
                    outcome="failed",
                    error_code=PayrollErrorCode.CALC_RUN_FAILED.value,
                    message=PAYROLL_ERROR_MESSAGES[PayrollErrorCode.CALC_RUN_FAILED],
                )
            )
    return RecalcAllPublic(
        company_id=company_id,
        data=outcomes,
        recalculated_count=sum(
            1 for item in outcomes if item.outcome == "recalculated"
        ),
        skipped_count=sum(1 for item in outcomes if item.outcome == "skipped"),
        failed_count=sum(1 for item in outcomes if item.outcome == "failed"),
    )


def list_calc_runs(
    session: Session,
    *,
    company_id: uuid.UUID,
    month: date,
    skip: int,
    limit: int,
) -> PayrollCalcRunsPublic:
    get_company_or_404(session, company_id)
    month_start = _month_start(month)
    month_row = month_state.existing_month(session, company_id, month_start)
    if month_row is None:
        return PayrollCalcRunsPublic(data=[], count=0)
    filters = [col(PayrollCalcRun.payroll_month_id) == month_row.id]
    statement = (
        select(PayrollCalcRun)
        .where(*filters)
        .order_by(
            col(PayrollCalcRun.started_at).desc(),
            col(PayrollCalcRun.id).desc(),
        )
    )
    count_statement = select(func.count()).select_from(PayrollCalcRun).where(*filters)
    runs, count = paginate(session, statement, count_statement, skip=skip, limit=limit)
    return PayrollCalcRunsPublic(
        data=[
            _run_public(
                run,
                company_id=company_id,
                month=month_start,
                include_snapshot=False,
            )
            for run in runs
        ],
        count=count,
    )


def get_calc_run(
    session: Session,
    *,
    company_id: uuid.UUID,
    calc_run_id: uuid.UUID,
    include_snapshot: bool,
) -> PayrollCalcRunPublic:
    get_company_or_404(session, company_id)
    row = session.exec(
        select(PayrollCalcRun, PayrollMonth)
        .join(
            PayrollMonth,
            col(PayrollCalcRun.payroll_month_id) == col(PayrollMonth.id),
        )
        .where(
            col(PayrollCalcRun.id) == calc_run_id,
            col(PayrollMonth.company_id) == company_id,
        )
    ).first()
    if row is None:
        raise DomainError(PayrollErrorCode.NOT_FOUND, RUN_NOT_FOUND_MESSAGE)
    run, month_row = row
    return _run_public(
        run,
        company_id=company_id,
        month=month_row.month,
        include_snapshot=include_snapshot,
    )


def list_snapshots(
    session: Session,
    *,
    company_id: uuid.UUID,
    month: date,
    skip: int,
    limit: int,
) -> PayrollMonthSnapshotsPublic:
    get_company_or_404(session, company_id)
    month_start = _month_start(month)
    month_row = month_state.existing_month(session, company_id, month_start)
    if month_row is None:
        return PayrollMonthSnapshotsPublic(data=[], count=0)
    filters = [col(PayrollMonthSnapshot.payroll_month_id) == month_row.id]
    statement = (
        select(PayrollMonthSnapshot)
        .where(*filters)
        .order_by(
            col(PayrollMonthSnapshot.version).desc(),
            col(PayrollMonthSnapshot.id).desc(),
        )
    )
    count_statement = (
        select(func.count()).select_from(PayrollMonthSnapshot).where(*filters)
    )
    rows, count = paginate(session, statement, count_statement, skip=skip, limit=limit)
    return PayrollMonthSnapshotsPublic(
        data=[snapshot_service.snapshot_brief(row) for row in rows],
        count=count,
    )


def get_snapshot(
    session: Session,
    *,
    company_id: uuid.UUID,
    snapshot_id: uuid.UUID,
    include_payload: bool,
) -> PayrollMonthSnapshotPublic:
    get_company_or_404(session, company_id)
    row = session.exec(
        select(PayrollMonthSnapshot, PayrollMonth)
        .join(
            PayrollMonth,
            col(PayrollMonthSnapshot.payroll_month_id) == col(PayrollMonth.id),
        )
        .where(
            col(PayrollMonthSnapshot.id) == snapshot_id,
            col(PayrollMonth.company_id) == company_id,
        )
    ).first()
    if row is None:
        raise DomainError(PayrollErrorCode.NOT_FOUND, SNAPSHOT_NOT_FOUND_MESSAGE)
    snapshot, _month_row = row
    return snapshot_service.snapshot_public(snapshot, include_payload=include_payload)


def list_events(
    session: Session,
    *,
    company_id: uuid.UUID,
    month: date,
    skip: int,
    limit: int,
) -> PayrollMonthEventsPublic:
    get_company_or_404(session, company_id)
    month_start = _month_start(month)
    month_row = month_state.existing_month(session, company_id, month_start)
    if month_row is None:
        return PayrollMonthEventsPublic(data=[], count=0)
    filters = [col(PayrollMonthEvent.payroll_month_id) == month_row.id]
    statement = (
        select(PayrollMonthEvent)
        .where(*filters)
        .order_by(
            col(PayrollMonthEvent.created_at).desc(),
            col(PayrollMonthEvent.id).desc(),
        )
    )
    count_statement = (
        select(func.count()).select_from(PayrollMonthEvent).where(*filters)
    )
    rows, count = paginate(session, statement, count_statement, skip=skip, limit=limit)
    return PayrollMonthEventsPublic(
        data=[
            PayrollMonthEventPublic(
                id=row.id,
                event=row.event,
                from_status=PayrollMonthStatus(row.from_status),
                to_status=PayrollMonthStatus(row.to_status),
                calc_run_id=row.calc_run_id,
                snapshot_id=row.snapshot_id,
                reason=row.reason,
                operator_id=row.operator_id,
                operator_name=row.operator_name,
                created_at=row.created_at,
            )
            for row in rows
        ],
        count=count,
    )


__all__ = [
    "calculate_month",
    "checklist",
    "confirm_month",
    "delete_month",
    "get_calc_run",
    "get_month",
    "get_snapshot",
    "list_calc_runs",
    "list_events",
    "list_months",
    "list_snapshots",
    "pay_month",
    "recalculate_all",
    "unconfirm_month",
    "unlock_month",
]
