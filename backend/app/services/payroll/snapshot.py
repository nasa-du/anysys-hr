"""Self-contained paid-month snapshot payloads (spec 4.14 and 8.6).

Paying appends a version whose payload reproduces the paid results without
reading current configuration, current inputs, current attendance, or current
employee profiles. The snapshot is the only value-level history for a paid
month; unlocking retains it and paying again appends a new version.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any

from sqlmodel import Session, col, select

from app.enums import SalaryFieldCategory
from app.models import (
    Company,
    Employee,
    PayrollCalcRun,
    PayrollMonth,
    PayrollMonthSnapshot,
    PayrollResult,
    PayrollResultValue,
    SalaryFieldDef,
)
from app.schemas_payroll.months import (
    PayrollMonthSnapshotBriefPublic,
    PayrollMonthSnapshotPublic,
)
from app.services.payroll.calc.contracts import decimal_text
from app.services.payroll.calc.kernel import TOTAL_FIELD_KEYS
from app.services.payroll.formula.catalog import field_format

SNAPSHOT_SCHEMA_VERSION = 1
DISPLAY_QUANTA = {
    "money": Decimal("0.01"),
    "days": Decimal("0.1"),
    "hours": Decimal("0.01"),
}
AMOUNT_QUANTUM = Decimal("0.01")


def _result_values(
    session: Session, result_ids: list[uuid.UUID]
) -> dict[uuid.UUID, list[tuple[PayrollResultValue, SalaryFieldDef]]]:
    if not result_ids:
        return {}
    rows = session.exec(
        select(PayrollResultValue, SalaryFieldDef)
        .join(
            SalaryFieldDef,
            col(PayrollResultValue.field_def_id) == col(SalaryFieldDef.id),
        )
        .where(col(PayrollResultValue.result_id).in_(result_ids))
        .order_by(
            col(SalaryFieldDef.display_order).asc(),
            col(SalaryFieldDef.field_key).asc(),
        )
    ).all()
    grouped: dict[uuid.UUID, list[tuple[PayrollResultValue, SalaryFieldDef]]] = {}
    for value, field in rows:
        grouped.setdefault(value.result_id, []).append((value, field))
    return grouped


def _totals(
    fields: dict[str, dict[str, Any]],
) -> dict[str, str]:
    return {key: fields.get(key, {}).get("value", "0.00") for key in TOTAL_FIELD_KEYS}


def present_value_for(
    field_key: str, category: SalaryFieldCategory, value: Decimal
) -> str:
    """Render one value at the display scale its field format implies."""
    display_format = field_format(field_key, category)
    quantum = DISPLAY_QUANTA.get(display_format)
    if quantum is not None:
        return format(value.quantize(quantum), "f")
    text = format(value, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return "0" if text in {"", "-0"} else text


def present_value(value: Decimal, field: SalaryFieldDef) -> str:
    """Render one result value at its display scale (spec 1.2)."""
    return present_value_for(field.field_key, field.category, value)


def build_payload(
    session: Session,
    *,
    month_row: PayrollMonth,
    calc_run: PayrollCalcRun,
    paid_at: datetime,
    paid_by: uuid.UUID,
    paid_by_name: str,
) -> dict[str, Any]:
    """Build the self-contained payload for one payment version."""
    company = session.get(Company, month_row.company_id)
    results = list(
        session.exec(
            select(PayrollResult)
            .where(col(PayrollResult.payroll_month_id) == month_row.id)
            .order_by(
                col(PayrollResult.dept_code).asc(), col(PayrollResult.employee_id).asc()
            )
        ).all()
    )
    employee_ids = [result.employee_id for result in results]
    employees = {
        employee.id: employee
        for employee in session.exec(
            select(Employee).where(col(Employee.id).in_(employee_ids))
        ).all()
    }
    values_by_result = _result_values(session, [result.id for result in results])

    employee_payloads: list[dict[str, Any]] = []
    total_amounts = {key: Decimal("0.00") for key in TOTAL_FIELD_KEYS}
    for result in results:
        employee = employees.get(result.employee_id)
        field_payloads: dict[str, dict[str, Any]] = {}
        for value, field in values_by_result.get(result.id, []):
            field_payloads[field.field_key] = {
                "label": field.label,
                "category": field.category.value,
                "display_order": field.display_order,
                "visible": field.visible,
                "value": present_value(value.value, field),
                "source": value.source.value,
                "produced_by_run_id": str(value.produced_by_run_id),
            }
        totals = _totals(field_payloads)
        for key in TOTAL_FIELD_KEYS:
            total_amounts[key] += Decimal(
                field_payloads.get(key, {}).get("value", "0.00")
            )
        employee_payloads.append(
            {
                "result_id": str(result.id),
                "employee_id": str(result.employee_id),
                "employee_no": employee.employee_no if employee is not None else "",
                "employee_name": employee.name if employee is not None else "",
                "company_name": company.company_name if company is not None else "",
                "position_id": str(result.position_id),
                "position_code": result.position_code,
                "position_name": result.position_name,
                "dept_id": str(result.dept_id),
                "dept_code": result.dept_code,
                "dept_name": result.dept_name,
                "dept_path": result.dept_path,
                "cost_org_id": (
                    str(result.cost_org_id) if result.cost_org_id is not None else None
                ),
                "cost_org_code": result.cost_org_code,
                "cost_org_name": result.cost_org_name,
                "cost_org_path": result.cost_org_path,
                "calc_scheme_id": str(result.calc_scheme_id),
                "attendance_source": result.attendance_source,
                "fields": field_payloads,
                "totals": totals,
            }
        )

    return {
        "schema_version": SNAPSHOT_SCHEMA_VERSION,
        "paid_at": paid_at.isoformat(),
        "paid_by": str(paid_by),
        "paid_by_name": paid_by_name,
        "config_snapshot": calc_run.config_snapshot,
        "input_snapshot": calc_run.input_snapshot,
        "attendance_source": _attendance_source(calc_run),
        "results": employee_payloads,
        "headcount": len(employee_payloads),
        "result_count": len(employee_payloads),
        "totals": {
            key: decimal_text(value.quantize(AMOUNT_QUANTUM))
            for key, value in total_amounts.items()
        },
    }


def _attendance_source(calc_run: PayrollCalcRun) -> dict[str, Any]:
    return {
        "attendance_month_id": (
            str(calc_run.attendance_month_id)
            if calc_run.attendance_month_id is not None
            else None
        ),
        "attendance_snapshot_id": (
            str(calc_run.attendance_snapshot_id)
            if calc_run.attendance_snapshot_id is not None
            else None
        ),
        "attendance_snapshot_version": calc_run.attendance_snapshot_version,
        "attendance_calc_run_id": (
            str(calc_run.attendance_calc_run_id)
            if calc_run.attendance_calc_run_id is not None
            else None
        ),
        "calc_version": calc_run.calc_version,
        "rules_version": calc_run.rules_version,
        "locked_at": (
            calc_run.attendance_locked_at.isoformat()
            if calc_run.attendance_locked_at is not None
            else None
        ),
    }


def latest_snapshot(
    session: Session, month_id: uuid.UUID
) -> PayrollMonthSnapshot | None:
    """Return the newest paid snapshot for a month, if any."""
    return session.exec(
        select(PayrollMonthSnapshot)
        .where(col(PayrollMonthSnapshot.payroll_month_id) == month_id)
        .order_by(
            col(PayrollMonthSnapshot.version).desc(),
            col(PayrollMonthSnapshot.id).desc(),
        )
    ).first()


def snapshot_brief(snapshot: PayrollMonthSnapshot) -> PayrollMonthSnapshotBriefPublic:
    payload = snapshot.payload or {}
    totals = payload.get("totals")
    return PayrollMonthSnapshotBriefPublic(
        id=snapshot.id,
        version=snapshot.version,
        paid_at=snapshot.paid_at,
        paid_by=snapshot.paid_by,
        paid_by_name=snapshot.paid_by_name,
        schema_version=_int_or_none(payload.get("schema_version")),
        headcount=_int_or_none(payload.get("headcount")) or 0,
        result_count=_int_or_none(payload.get("result_count")) or 0,
        totals=totals if isinstance(totals, dict) else {},
    )


def snapshot_public(
    snapshot: PayrollMonthSnapshot, *, include_payload: bool
) -> PayrollMonthSnapshotPublic:
    brief = snapshot_brief(snapshot)
    return PayrollMonthSnapshotPublic(
        **brief.model_dump(),
        payroll_month_id=snapshot.payroll_month_id,
        calc_run_id=snapshot.calc_run_id,
        payload=snapshot.payload if include_payload else None,
    )


def _int_or_none(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    return None


__all__ = [
    "SNAPSHOT_SCHEMA_VERSION",
    "build_payload",
    "latest_snapshot",
    "snapshot_brief",
    "snapshot_public",
]
