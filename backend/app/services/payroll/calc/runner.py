"""Explicit payroll calculation orchestration and database adapter.

The runner holds the company-month lock across the whole operation, creates a
``running`` run in a short transaction (so failures always have an audit row),
freezes configuration/input/attendance, evaluates the pure kernel, and either
persists results and the calculated month in one transaction or records a
failed run while leaving prior results and month state untouched (spec 8.3,
8.4, 8.5). It adds no API route; C2 owns the month endpoints.
"""

from __future__ import annotations

import time
import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlmodel import Session, col, select

from app.core.errors import DomainError
from app.enums import PayrollCalcRunStatus, PayrollCalcRunTrigger
from app.models import PayrollCalcRun, PayrollMonth, User, get_datetime_utc
from app.schemas_payroll.common import (
    ConsistencyViolationPublic,
    FormulaErrorPublic,
)
from app.services.companies import get_company_or_404
from app.services.payroll import month_state
from app.services.payroll.calc import attendance_source, context, persistence
from app.services.payroll.calc.contracts import (
    CONFIG_SNAPSHOT_VERSION,
    AttendanceContract,
    CalculationOutcome,
    CalculationRequest,
    ConfigContract,
    InputContract,
    decimal_text,
)
from app.services.payroll.calc.kernel import (
    TOTAL_FIELD_KEYS,
    CalculationContractError,
    CalculationTimeout,
    run_calculation,
    summary_payload,
)
from app.services.payroll.common import user_display_name
from app.services.payroll.errors import PAYROLL_ERROR_MESSAGES, PayrollErrorCode

BATCH_WALL_CLOCK_SECONDS = 60.0


class _OutcomeFailure(Exception):
    """Carries a failed kernel outcome and its persisted run summary."""

    def __init__(self, error: DomainError, summary: dict[str, Any]) -> None:
        self.error = error
        self.summary = summary
        super().__init__(error.message)


def calculate_month(
    session: Session,
    *,
    company_id: uuid.UUID,
    month: date,
    actor: User | None = None,
    refresh_attendance: bool = False,
    deadline_seconds: float = BATCH_WALL_CLOCK_SECONDS,
) -> PayrollCalcRun:
    """Calculate one company-month explicitly and persist its results."""
    get_company_or_404(session, company_id)
    month_start = month.replace(day=1)
    operation_started = time.monotonic()
    deadline_at = operation_started + deadline_seconds
    with month_state.calculation_lock(session, company_id, month_start):
        return _calculate_locked(
            session,
            company_id=company_id,
            month_start=month_start,
            actor=actor,
            refresh_attendance=refresh_attendance,
            deadline_at=deadline_at,
        )


def _calculate_locked(
    session: Session,
    *,
    company_id: uuid.UUID,
    month_start: date,
    actor: User | None,
    refresh_attendance: bool,
    deadline_at: float,
) -> PayrollCalcRun:
    started_at = get_datetime_utc()
    month_row = month_state.get_or_create_month(session, company_id, month_start)
    month_state.ensure_month_editable(month_row)
    month_id = month_row.id
    trigger = _resolve_trigger(
        session,
        month_id=month_id,
        refresh_attendance=refresh_attendance,
    )
    run = PayrollCalcRun(
        payroll_month_id=month_id,
        trigger=trigger,
        status=PayrollCalcRunStatus.RUNNING,
        config_snapshot_version=CONFIG_SNAPSHOT_VERSION,
        config_snapshot={},
        input_version=month_row.input_version,
        input_snapshot={},
        triggered_by=actor.id if actor is not None else None,
        triggered_by_name=user_display_name(actor) if actor is not None else None,
        started_at=started_at,
    )
    session.add(run)
    session.commit()
    session.refresh(run)

    resolved_config: ConfigContract | None = None
    resolved_input: InputContract | None = None
    resolved_attendance: AttendanceContract | None = None
    outcome: CalculationOutcome | None = None
    try:
        current_month = session.get(PayrollMonth, month_id)
        if current_month is None:
            raise RuntimeError("payroll month disappeared during calculation")
        config, historical = context.resolve_config_for_run(
            session, company_id=company_id, month_row=current_month
        )
        resolved_config = config
        employees = context.resolve_employee_scope(
            session, company_id=company_id, month=month_start
        )
        context.validate_scope_configuration(config, employees)
        resolved_input = context.resolve_input_contract(
            session,
            month_row=current_month,
            employees=employees,
            catalog=config.catalog,
        )
        resolved_attendance = attendance_source.load_attendance_contract(
            session,
            company_id=company_id,
            month=month_start,
            employees=employees,
        )
        outcome = run_calculation(
            CalculationRequest(
                company_id=company_id,
                month=month_start,
                employees=employees,
                config=config,
                inputs=resolved_input,
                attendance=resolved_attendance,
                config_stale=(current_month.config_stale and not historical),
                deadline_at=deadline_at,
            )
        )
        if not outcome.success:
            raise _OutcomeFailure(
                _build_outcome_error(run.id, outcome), summary_payload(outcome)
            )

        _persist_success(
            session,
            run_id=run.id,
            month_id=month_id,
            company_id=company_id,
            historical=historical,
            config=resolved_config,
            inputs=resolved_input,
            attendance=resolved_attendance,
            outcome=outcome,
            finished_at=get_datetime_utc(),
        )
    except _OutcomeFailure as failure:
        session.rollback()
        _record_failure(
            session,
            run_id=run.id,
            config=resolved_config,
            inputs=resolved_input,
            attendance=resolved_attendance,
            finished_at=get_datetime_utc(),
            error_code=str(failure.error.code),
            error_message=failure.error.message,
            summary=failure.summary,
        )
        raise failure.error
    except CalculationTimeout as error:
        session.rollback()
        _record_failure(
            session,
            run_id=run.id,
            config=resolved_config,
            inputs=resolved_input,
            attendance=resolved_attendance,
            finished_at=get_datetime_utc(),
            error_code=PayrollErrorCode.CALC_TIMEOUT.value,
            error_message=PAYROLL_ERROR_MESSAGES[PayrollErrorCode.CALC_TIMEOUT],
            summary={
                "error_code": PayrollErrorCode.CALC_TIMEOUT.value,
                "message": PAYROLL_ERROR_MESSAGES[PayrollErrorCode.CALC_TIMEOUT],
            },
        )
        raise DomainError(
            PayrollErrorCode.CALC_TIMEOUT,
            PAYROLL_ERROR_MESSAGES[PayrollErrorCode.CALC_TIMEOUT],
            calc_run_id=run.id,
        ) from error
    except DomainError as error:
        session.rollback()
        _record_failure(
            session,
            run_id=run.id,
            config=resolved_config,
            inputs=resolved_input,
            attendance=resolved_attendance,
            finished_at=get_datetime_utc(),
            error_code=str(error.code),
            error_message=error.message,
            summary=_domain_error_summary(error),
        )
        # The API contract attaches the persisted run id to every failed
        # calculation response so the page can open the retained run.
        if error.calc_run_id is None:
            error.calc_run_id = run.id
        raise
    except CalculationContractError as error:
        session.rollback()
        _record_failure(
            session,
            run_id=run.id,
            config=resolved_config,
            inputs=resolved_input,
            attendance=resolved_attendance,
            finished_at=get_datetime_utc(),
            error_code=PayrollErrorCode.CALC_RUN_FAILED.value,
            error_message=str(error)[:500],
            summary={
                "error_code": PayrollErrorCode.CALC_RUN_FAILED.value,
                "message": str(error)[:500],
            },
        )
        raise DomainError(
            PayrollErrorCode.CALC_RUN_FAILED,
            PAYROLL_ERROR_MESSAGES[PayrollErrorCode.CALC_RUN_FAILED],
            calc_run_id=run.id,
        ) from error
    except Exception as error:
        session.rollback()
        _record_failure(
            session,
            run_id=run.id,
            config=resolved_config,
            inputs=resolved_input,
            attendance=resolved_attendance,
            finished_at=get_datetime_utc(),
            error_code=PayrollErrorCode.CALC_RUN_FAILED.value,
            error_message=PAYROLL_ERROR_MESSAGES[PayrollErrorCode.CALC_RUN_FAILED],
            summary={
                "error_code": PayrollErrorCode.CALC_RUN_FAILED.value,
                "message": PAYROLL_ERROR_MESSAGES[PayrollErrorCode.CALC_RUN_FAILED],
            },
        )
        raise DomainError(
            PayrollErrorCode.CALC_RUN_FAILED,
            PAYROLL_ERROR_MESSAGES[PayrollErrorCode.CALC_RUN_FAILED],
            calc_run_id=run.id,
        ) from error

    session.refresh(run)
    return run


def _resolve_trigger(
    session: Session,
    *,
    month_id: uuid.UUID,
    refresh_attendance: bool,
) -> PayrollCalcRunTrigger:
    if refresh_attendance:
        return PayrollCalcRunTrigger.ATTENDANCE_REFRESH
    previous = context.last_successful_run(session, month_id)
    return (
        PayrollCalcRunTrigger.MANUAL
        if previous is not None
        else PayrollCalcRunTrigger.INITIAL
    )


def _persist_success(
    session: Session,
    *,
    run_id: uuid.UUID,
    month_id: uuid.UUID,
    company_id: uuid.UUID,
    historical: bool,
    config: ConfigContract,
    inputs: InputContract,
    attendance: AttendanceContract,
    outcome: CalculationOutcome,
    finished_at: datetime,
) -> None:
    locked_month = session.exec(
        select(PayrollMonth).where(col(PayrollMonth.id) == month_id).with_for_update()
    ).one()
    # A concurrent confirm/pay must never be overwritten by this run. The C2
    # month operations share the calculation lock, but the row re-check keeps
    # this transaction safe on its own.
    month_state.ensure_month_editable(locked_month)
    run = session.get(PayrollCalcRun, run_id)
    if run is None:
        raise RuntimeError("payroll calc run disappeared during persistence")

    config_stale: bool | None = None
    config_stale_detail: dict[str, Any] | None = None
    if not historical:
        current_vector = context.revision_vector(session, company_id=company_id)
        config_stale = current_vector != config.config_revision_vector
        if config_stale:
            config_stale_detail = {
                "reason": "config_changed_during_calculation",
                "calc_run_id": str(run.id),
                "checked_at": finished_at.isoformat(),
            }

    _fill_run_snapshots(
        run,
        config=config,
        inputs=inputs,
        attendance=attendance,
    )
    run.status = PayrollCalcRunStatus.SUCCEEDED
    run.summary = summary_payload(outcome)
    run.error_code = None
    run.error_message = None
    run.finished_at = finished_at
    session.add(run)
    persistence.persist_results(
        session, month_row=locked_month, calc_run=run, outcome=outcome
    )
    persistence.update_month_success(
        session,
        month_row=locked_month,
        finished_at=finished_at,
        config_stale=config_stale,
        config_stale_detail=config_stale_detail,
    )
    session.commit()


def _record_failure(
    session: Session,
    *,
    run_id: uuid.UUID,
    config: ConfigContract | None,
    inputs: InputContract | None,
    attendance: AttendanceContract | None,
    finished_at: datetime,
    error_code: str,
    error_message: str,
    summary: dict[str, Any],
) -> None:
    """Write the failed run in its own transaction; results stay untouched."""
    run = session.get(PayrollCalcRun, run_id)
    if run is None:
        raise RuntimeError("payroll calc run disappeared before failure record")
    if config is not None or inputs is not None or attendance is not None:
        _fill_run_snapshots(
            run,
            config=config,
            inputs=inputs,
            attendance=attendance,
        )
    _fill_summary_defaults(
        summary,
        elapsed_ms=int((finished_at - run.started_at).total_seconds() * 1000),
    )
    run.status = PayrollCalcRunStatus.FAILED
    run.error_code = error_code[:50]
    run.error_message = error_message[:500]
    run.summary = summary
    run.finished_at = finished_at
    session.add(run)
    session.commit()


def _fill_summary_defaults(summary: dict[str, Any], *, elapsed_ms: int) -> None:
    """Keep every failed-run summary on the same base shape (spec 4.11)."""
    summary.setdefault("employee_count", 0)
    summary.setdefault("result_count", 0)
    summary.setdefault(
        "totals", dict.fromkeys(TOTAL_FIELD_KEYS, decimal_text(Decimal("0.00")))
    )
    summary.setdefault("negative_net_count", 0)
    summary.setdefault("warning_count", 0)
    summary.setdefault("warning_counts", {})
    summary.setdefault("formula_error_count", 0)
    summary.setdefault("violation_count", 0)
    summary.setdefault("elapsed_ms", elapsed_ms)


def _fill_run_snapshots(
    run: PayrollCalcRun,
    *,
    config: ConfigContract | None,
    inputs: InputContract | None,
    attendance: AttendanceContract | None,
) -> None:
    if config is not None:
        run.config_snapshot_version = config.schema_version
        run.config_snapshot = config.to_snapshot()
    if inputs is not None:
        run.input_version = inputs.input_version
        run.input_snapshot = inputs.to_snapshot()
    if attendance is not None:
        run.attendance_month_id = attendance.attendance_month_id
        run.attendance_snapshot_id = attendance.attendance_snapshot_id
        run.attendance_snapshot_version = attendance.attendance_snapshot_version
        run.attendance_calc_run_id = attendance.attendance_calc_run_id
        run.calc_version = attendance.calc_version
        run.rules_version = attendance.rules_version
        run.attendance_locked_at = attendance.locked_at


def _build_outcome_error(run_id: uuid.UUID, outcome: CalculationOutcome) -> DomainError:
    formula_errors = [
        FormulaErrorPublic(
            code=entry.error.code.value,
            message=entry.error.message,
            field_key=entry.error.field_key,
            position=entry.error.position,
            params=entry.payload()["params"],
        )
        for entry in outcome.formula_errors
    ]
    violations = [
        ConsistencyViolationPublic(
            employee_id=entry.employee_id,
            employee_no=entry.employee_no,
            employee_name=entry.employee_name,
            field_key=entry.check,
            check=entry.check,
            expected=decimal_text(entry.expected),
            actual=decimal_text(entry.actual),
        )
        for entry in outcome.violations
    ]
    if outcome.error_code is PayrollErrorCode.FORMULA_CONSISTENCY_FAILED:
        return DomainError(
            PayrollErrorCode.FORMULA_CONSISTENCY_FAILED,
            PAYROLL_ERROR_MESSAGES[PayrollErrorCode.FORMULA_CONSISTENCY_FAILED],
            calc_run_id=run_id,
            formula_errors=formula_errors,
            violations=violations,
        )
    return DomainError(
        PayrollErrorCode.CALC_RUN_FAILED,
        PAYROLL_ERROR_MESSAGES[PayrollErrorCode.CALC_RUN_FAILED],
        calc_run_id=run_id,
        formula_errors=formula_errors,
        violations=violations,
    )


def _domain_error_summary(error: DomainError) -> dict[str, Any]:
    summary: dict[str, Any] = {
        "error_code": str(error.code),
        "message": error.message,
        "blocker_count": error.blocker_count or 0,
        "formula_error_count": len(error.formula_errors),
        "violation_count": len(error.violations),
    }
    if error.blockers:
        summary["blockers"] = [
            blocker.model_dump(mode="json") for blocker in error.blockers
        ]
    if error.formula_errors:
        summary["formula_errors"] = [
            formula_error.model_dump(mode="json")
            for formula_error in error.formula_errors
        ]
    if error.violations:
        summary["violations"] = [
            violation.model_dump(mode="json") for violation in error.violations
        ]
    return summary
