"""Department payroll summary and its Excel export (spec 10.4 and 12.3.13).

The tree is built from the frozen ``dept_path`` captured on each payroll
result, never from the current department tree: moves, renames, deactivations,
and deletions never rewrite history. Every node on a path is incremented, so a
parent row includes all descendants (inclusive roll-up); the company total is
the whole-company result set.

Paid months read the latest paid snapshot; other months read the current
successful calculation run. A month without a successful run returns an empty
table plus its month status, and its Excel export is an empty workbook with the
same explanation sheet. The export writes exactly one ``payroll_export`` audit
row and never records amounts.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlmodel import Session, col, select

from app.core.errors import DomainError
from app.enums import (
    PayrollExportStatus,
    PayrollExportType,
    PayrollMonthStatus,
)
from app.models import (
    PayrollCalcRun,
    PayrollExport,
    PayrollMonth,
    PayrollMonthSnapshot,
    PayrollResult,
    PayrollResultValue,
    SalaryFieldDef,
    User,
    get_datetime_utc,
)
from app.schemas_payroll.months import PayrollMonthPublic
from app.schemas_payroll.reports import (
    DepartmentSummaryDataSource,
    DepartmentSummaryPublic,
    DepartmentSummaryRowPublic,
    DepartmentSummaryTotalsPublic,
)
from app.services.companies import get_company_or_404
from app.services.payroll import month_state
from app.services.payroll import months as month_service
from app.services.payroll import snapshot as snapshot_service
from app.services.payroll.calc import context as calc_context
from app.services.payroll.common import (
    PAYROLL_MONTH_STATUS_LABELS,
    SHANGHAI,
    user_display_name,
)
from app.services.payroll.errors import PAYROLL_ERROR_MESSAGES, PayrollErrorCode
from app.services.payroll.export_render import (
    DEPARTMENT_SUMMARY_TEMPLATE_VERSION,
    DepartmentSummaryExcelRow,
    DepartmentSummaryExcelTotal,
    content_disposition,
    department_summary_ascii_filename,
    department_summary_filename,
    render_department_summary_xlsx,
)

AMOUNT_KEYS: tuple[str, ...] = (
    "gross",
    "social_this",
    "tax",
    "paid_advance",
    "net",
)

SUMMARY_FILTER: dict[str, Any] = {"scope": "company"}
AMOUNT_QUANTUM = Decimal("0.01")


@dataclass(slots=True)
class _Node:
    dept_id: uuid.UUID
    dept_code: str
    dept_name: str
    level: int
    parent_key: str | None
    children: set[str] = field(default_factory=set)
    headcount: int = 0
    gross: Decimal = Decimal("0")
    social_this: Decimal = Decimal("0")
    tax: Decimal = Decimal("0")
    paid_advance: Decimal = Decimal("0")
    net: Decimal = Decimal("0")

    def add(self, amounts: Mapping[str, Decimal]) -> None:
        self.headcount += 1
        self.gross += amounts["gross"]
        self.social_this += amounts["social_this"]
        self.tax += amounts["tax"]
        self.paid_advance += amounts["paid_advance"]
        self.net += amounts["net"]


@dataclass(frozen=True, slots=True)
class _ReportContext:
    month_public: PayrollMonthPublic
    data_source: DepartmentSummaryDataSource
    snapshot: PayrollMonthSnapshot | None
    success_run: PayrollCalcRun | None


def _money(value: Decimal) -> str:
    return format(value.quantize(AMOUNT_QUANTUM), "f")


def _amounts(row: Mapping[str, Any]) -> dict[str, Decimal]:
    """Read the five amount keys, defaulting missing values to zero."""
    amounts: dict[str, Decimal] = {}
    for key in AMOUNT_KEYS:
        try:
            amounts[key] = Decimal(str(row.get(key, "0")))
        except ArithmeticError, ValueError:
            amounts[key] = Decimal("0")
    return amounts


def _path_nodes(raw: Any) -> list[Mapping[str, Any]]:
    if not isinstance(raw, list):
        return []
    return [
        node
        for node in raw
        if isinstance(node, Mapping) and "id" in node and "code" in node and "name" in node
    ]


def _current_entries(
    session: Session, month_row: PayrollMonth
) -> list[tuple[list[Mapping[str, Any]], dict[str, Decimal]]]:
    results = list(
        session.exec(
            select(PayrollResult)
            .where(col(PayrollResult.payroll_month_id) == month_row.id)
            .order_by(
                col(PayrollResult.dept_code).asc(),
                col(PayrollResult.employee_id).asc(),
            )
        ).all()
    )
    if not results:
        return []
    values: dict[uuid.UUID, dict[str, Decimal]] = {}
    rows = session.exec(
        select(PayrollResultValue, SalaryFieldDef)
        .join(
            SalaryFieldDef,
            col(PayrollResultValue.field_def_id) == col(SalaryFieldDef.id),
        )
        .where(
            col(PayrollResultValue.result_id).in_([result.id for result in results]),
            col(SalaryFieldDef.field_key).in_(AMOUNT_KEYS),
        )
    ).all()
    for value, field_def in rows:
        values.setdefault(value.result_id, {})[field_def.field_key] = value.value
    return [
        (_path_nodes(result.dept_path), _amounts(values.get(result.id, {})))
        for result in results
    ]


def _snapshot_company_name(payload: Mapping[str, Any]) -> str | None:
    raw_results = payload.get("results")
    if not isinstance(raw_results, list):
        return None
    for raw in raw_results:
        if not isinstance(raw, Mapping):
            continue
        name = raw.get("company_name")
        if isinstance(name, str) and name:
            return name
    return None


def _snapshot_entries(
    payload: Mapping[str, Any],
) -> list[tuple[list[Mapping[str, Any]], dict[str, Decimal]]]:
    raw_results = payload.get("results")
    if not isinstance(raw_results, list):
        return []
    entries: list[tuple[list[Mapping[str, Any]], dict[str, Decimal]]] = []
    for raw in raw_results:
        if not isinstance(raw, Mapping):
            continue
        fields = raw.get("fields")
        values: dict[str, str] = {}
        if isinstance(fields, Mapping):
            for key in AMOUNT_KEYS:
                entry = fields.get(key)
                if isinstance(entry, Mapping):
                    values[key] = str(entry.get("value", "0"))
        entries.append((_path_nodes(raw.get("dept_path")), _amounts(values)))
    return entries


def _build_tree(
    entries: list[tuple[list[Mapping[str, Any]], dict[str, Decimal]]],
) -> list[DepartmentSummaryRowPublic]:
    """Aggregate each result into every path node, then return pre-order rows."""
    nodes: dict[str, _Node] = {}
    for path, amounts in entries:
        parent_key: str | None = None
        for index, raw in enumerate(path):
            key = str(raw["id"])
            node = nodes.get(key)
            if node is None:
                node = _Node(
                    dept_id=uuid.UUID(key),
                    dept_code=str(raw["code"]),
                    dept_name=str(raw["name"]),
                    level=index + 1,
                    parent_key=parent_key,
                )
                nodes[key] = node
            if parent_key is not None:
                nodes[parent_key].children.add(key)
            node.add(amounts)
            parent_key = key

    ordered: list[DepartmentSummaryRowPublic] = []

    def visit(key: str) -> None:
        node = nodes[key]
        ordered.append(
            DepartmentSummaryRowPublic(
                dept_id=node.dept_id,
                dept_code=node.dept_code,
                dept_name=node.dept_name,
                level=node.level,
                headcount=node.headcount,
                gross=_money(node.gross),
                social_this=_money(node.social_this),
                tax=_money(node.tax),
                paid_advance=_money(node.paid_advance),
                net=_money(node.net),
            )
        )
        for child_key in sorted(
            node.children,
            key=lambda item: (nodes[item].dept_code, nodes[item].dept_name),
        ):
            visit(child_key)

    for key in sorted(
        (item for item, node in nodes.items() if node.parent_key is None),
        key=lambda item: (nodes[item].dept_code, nodes[item].dept_name),
    ):
        visit(key)
    return ordered


def _totals(
    entries: list[tuple[list[Mapping[str, Any]], dict[str, Decimal]]],
) -> DepartmentSummaryTotalsPublic:
    total = {
        "gross": Decimal("0"),
        "social_this": Decimal("0"),
        "tax": Decimal("0"),
        "paid_advance": Decimal("0"),
        "net": Decimal("0"),
    }
    for _path, amounts in entries:
        for key in AMOUNT_KEYS:
            total[key] += amounts[key]
    return DepartmentSummaryTotalsPublic(
        headcount=len(entries),
        gross=_money(total["gross"]),
        social_this=_money(total["social_this"]),
        tax=_money(total["tax"]),
        paid_advance=_money(total["paid_advance"]),
        net=_money(total["net"]),
    )


def _empty_totals() -> DepartmentSummaryTotalsPublic:
    return DepartmentSummaryTotalsPublic(
        headcount=0,
        gross="0.00",
        social_this="0.00",
        tax="0.00",
        paid_advance="0.00",
        net="0.00",
    )


def _data_source_label(
    data_source: str,
    snapshot: PayrollMonthSnapshot | None,
    success_run: PayrollCalcRun | None,
) -> str:
    if data_source == "none":
        return "无成功核算结果"
    if data_source == "snapshot" and snapshot is not None:
        return f"已发快照 v{snapshot.version}"
    if data_source == "current" and success_run is not None:
        return f"当前成功核算批次 {success_run.id}"
    return "无成功核算结果"


def build_department_summary(
    session: Session, *, company_id: uuid.UUID, month: date
) -> tuple[DepartmentSummaryPublic, _ReportContext]:
    """Build the report and the audit context for one company-month."""
    company = get_company_or_404(session, company_id)
    month_start = month.replace(day=1)
    month_public = month_service.get_month(
        session, company_id=company_id, month=month_start
    )
    month_row = month_state.existing_month(session, company_id, month_start)
    snapshot = (
        snapshot_service.latest_snapshot(session, month_row.id)
        if month_row is not None
        else None
    )
    success_run = (
        calc_context.last_successful_run(session, month_row.id)
        if month_row is not None
        else None
    )
    entries: list[tuple[list[Mapping[str, Any]], dict[str, Decimal]]] = []
    data_source: DepartmentSummaryDataSource = "none"
    if month_row is None:
        entries = []
    elif month_row.status is PayrollMonthStatus.PAID:
        if snapshot is not None:
            data_source = "snapshot"
            payload = (
                snapshot.payload if isinstance(snapshot.payload, Mapping) else {}
            )
            entries = _snapshot_entries(payload)
    elif success_run is not None:
        data_source = "current"
        entries = _current_entries(session, month_row)

    company_name = company.company_name
    if data_source == "snapshot" and snapshot is not None:
        payload = snapshot.payload if isinstance(snapshot.payload, Mapping) else {}
        company_name = _snapshot_company_name(payload) or company_name

    summary = DepartmentSummaryPublic(
        company_id=company_id,
        company_name=company_name,
        month=month_start.strftime("%Y-%m"),
        status=month_public.status,
        needs_recalc=(
            month_public.needs_recalc
            or (
                data_source == "current"
                and month_public.status is PayrollMonthStatus.DRAFT
            )
        ),
        data_source=data_source,
        snapshot_version=(
            snapshot.version
            if data_source == "snapshot" and snapshot is not None
            else None
        ),
        calc_run_id=(
            success_run.id
            if data_source == "current" and success_run is not None
            else None
        ),
        generated_at=datetime.now(SHANGHAI),
        data=_build_tree(entries),
        totals=_totals(entries) if entries else _empty_totals(),
    )
    return summary, _ReportContext(
        month_public=month_public,
        data_source=data_source,
        snapshot=snapshot,
        success_run=success_run,
    )


def _record_export(
    session: Session,
    *,
    company_id: uuid.UUID,
    month: date,
    actor: User,
    month_public: PayrollMonthPublic,
    data_source: DepartmentSummaryDataSource,
    snapshot: PayrollMonthSnapshot | None,
    success_run: PayrollCalcRun | None,
    employee_count: int,
    status: PayrollExportStatus,
    error_code: str | None = None,
    error_message: str | None = None,
) -> None:
    now = get_datetime_utc()
    row = PayrollExport(
        company_id=company_id,
        month=month.replace(day=1),
        export_type=PayrollExportType.DEPARTMENT_SUMMARY_XLSX,
        format="xlsx",
        mode=None,
        snapshot_id=(
            snapshot.id
            if data_source == "snapshot" and snapshot is not None
            else None
        ),
        snapshot_version=(
            snapshot.version
            if data_source == "snapshot" and snapshot is not None
            else None
        ),
        calc_run_id=(
            success_run.id
            if data_source == "current" and success_run is not None
            else None
        ),
        month_status_at_creation=month_public.status.value,
        filter=SUMMARY_FILTER,
        filter_hash=hashlib.sha256(
            json.dumps(SUMMARY_FILTER, sort_keys=True, separators=(",", ":")).encode(
                "utf-8"
            )
        ).hexdigest(),
        employee_count=employee_count,
        status=status,
        progress_done=(
            employee_count if status is PayrollExportStatus.SUCCEEDED else 0
        ),
        progress_total=employee_count,
        error_code=error_code,
        error_message=error_message,
        created_at=now,
        started_at=now,
        finished_at=now,
        operator_id=actor.id,
        operator_name=user_display_name(actor),
        template_version=DEPARTMENT_SUMMARY_TEMPLATE_VERSION,
    )
    session.add(row)
    session.commit()


def export_department_summary(
    session: Session,
    *,
    company_id: uuid.UUID,
    month: date,
    actor: User,
) -> bytes:
    """Render the summary workbook and write its audit row."""
    summary, context = build_department_summary(
        session, company_id=company_id, month=month
    )
    month_start = month.replace(day=1)
    rows = [
        DepartmentSummaryExcelRow(
            dept_code=row.dept_code,
            dept_name=row.dept_name,
            level=row.level,
            headcount=row.headcount,
            gross=Decimal(row.gross),
            social_this=Decimal(row.social_this),
            tax=Decimal(row.tax),
            paid_advance=Decimal(row.paid_advance),
            net=Decimal(row.net),
        )
        for row in summary.data
    ]
    totals = DepartmentSummaryExcelTotal(
        headcount=summary.totals.headcount,
        gross=Decimal(summary.totals.gross),
        social_this=Decimal(summary.totals.social_this),
        tax=Decimal(summary.totals.tax),
        paid_advance=Decimal(summary.totals.paid_advance),
        net=Decimal(summary.totals.net),
    )
    note_rows = [
        ("公司", summary.company_name),
        ("月份", month_start.strftime("%Y-%m")),
        ("状态", PAYROLL_MONTH_STATUS_LABELS[summary.status]),
        (
            "数据源",
            _data_source_label(
                summary.data_source, context.snapshot, context.success_run
            ),
        ),
        ("生成时间", summary.generated_at.strftime("%Y-%m-%d %H:%M:%S")),
        ("模板版本", DEPARTMENT_SUMMARY_TEMPLATE_VERSION),
    ]
    try:
        content = render_department_summary_xlsx(
            rows=rows, totals=totals, note_rows=note_rows
        )
    except Exception as error:  # noqa: BLE001 - audit any renderer failure
        _record_export(
            session,
            company_id=company_id,
            month=month_start,
            actor=actor,
            month_public=context.month_public,
            data_source=context.data_source,
            snapshot=context.snapshot,
            success_run=context.success_run,
            employee_count=summary.totals.headcount,
            status=PayrollExportStatus.FAILED,
            error_code=PayrollErrorCode.ARTIFACT_WRITE_FAILED.value,
            error_message=PAYROLL_ERROR_MESSAGES[
                PayrollErrorCode.ARTIFACT_WRITE_FAILED
            ],
        )
        raise DomainError(
            PayrollErrorCode.ARTIFACT_WRITE_FAILED,
            PAYROLL_ERROR_MESSAGES[PayrollErrorCode.ARTIFACT_WRITE_FAILED],
        ) from error

    _record_export(
        session,
        company_id=company_id,
        month=month_start,
        actor=actor,
        month_public=context.month_public,
        data_source=context.data_source,
        snapshot=context.snapshot,
        success_run=context.success_run,
        employee_count=summary.totals.headcount,
        status=PayrollExportStatus.SUCCEEDED,
    )
    return content


def export_headers(month: date) -> dict[str, str]:
    return {
        "Content-Disposition": content_disposition(
            department_summary_filename(month),
            department_summary_ascii_filename(month),
        ),
        "Cache-Control": "no-store",
    }


__all__ = [
    "AMOUNT_KEYS",
    "build_department_summary",
    "export_department_summary",
    "export_headers",
]
