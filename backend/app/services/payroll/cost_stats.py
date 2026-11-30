"""Cost statistics and budget alerts (spec 11 and 12.3.14).

The report is a read-only projection of one company-month. Its four amount
columns are the fixed system fields ``gross``, ``social_this``, ``tax``, and
``net``; ``paid_advance`` never participates. Rows are current active cost
centers plus the nodes of the month's frozen cost paths plus 未分配. Every path
node is incremented, so a parent row includes all descendants (inclusive
roll-up); the tree is built in memory from one result query and one value
query, never from a summary table.

Budgets are current Basic Management configuration and apply to every month.
A parent budget covers its whole subtree and child budgets are reference only,
so budgets are never summed across levels; the company budget is the sum of
root budgets. A zero budget is 未设预算. Otherwise the state is 超预算 at or
above 100%, 接近预警 at or above ``warn_pct``, and 正常 below it; comparison
uses unrounded decimals, and exactly 100% is over budget.

Paid months read the latest paid snapshot; calculated, confirmed, and stale
draft months read the current successful run. A month without a successful run
returns an empty table plus its status, never a zero-spend tree.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any

from sqlmodel import Session, col, select

from app.core.errors import DomainError
from app.enums import PayrollMonthStatus
from app.models import (
    CostCenter,
    Employee,
    PayrollMonth,
    PayrollMonthSnapshot,
    PayrollResult,
    PayrollResultValue,
    SalaryFieldDef,
)
from app.schemas_payroll.cost_stats import (
    CostBudgetStatus,
    CostStatEmployeeRowPublic,
    CostStatEmployeesPublic,
    CostStatEmployeeTotalsPublic,
    CostStatsCompanyKpisPublic,
    CostStatsDataSource,
    CostStatsPublic,
    CostStatsRowPublic,
    CostStatsUnassignedPublic,
)
from app.schemas_payroll.months import PayrollMonthPublic
from app.schemas_payroll.results import PayrollResultPathNodePublic
from app.services.companies import get_company_or_404
from app.services.payroll import month_state
from app.services.payroll import months as month_service
from app.services.payroll import snapshot as snapshot_service
from app.services.payroll.calc import context as calc_context
from app.services.payroll.common import SHANGHAI, amount_text
from app.services.payroll.errors import PayrollErrorCode

AMOUNT_KEYS: tuple[str, ...] = ("gross", "social_this", "tax", "net")
RATE_QUANTUM = Decimal("0.1")
FILTER_CONFLICT_MESSAGE = "不能同时筛选成本中心和未分配"


@dataclass(frozen=True, slots=True)
class _PathNode:
    id: uuid.UUID
    code: str
    name: str

    def public(self) -> PayrollResultPathNodePublic:
        return PayrollResultPathNodePublic(id=self.id, code=self.code, name=self.name)


@dataclass(slots=True)
class _Amounts:
    gross: Decimal = Decimal("0")
    social_this: Decimal = Decimal("0")
    tax: Decimal = Decimal("0")
    net: Decimal = Decimal("0")

    def add(self, other: _Amounts) -> None:
        self.gross += other.gross
        self.social_this += other.social_this
        self.tax += other.tax
        self.net += other.net

    @property
    def values(self) -> tuple[Decimal, Decimal, Decimal, Decimal]:
        return (self.gross, self.social_this, self.tax, self.net)


@dataclass(frozen=True, slots=True)
class _StatEntry:
    path: tuple[_PathNode, ...]
    amounts: _Amounts


@dataclass(frozen=True, slots=True)
class _DrillRow:
    employee_id: uuid.UUID
    employee_no: str
    employee_name: str
    dept_code: str
    dept_name: str
    position_name: str
    cost_org_id: uuid.UUID | None
    cost_org_name: str | None
    path: tuple[_PathNode, ...]
    amounts: _Amounts

    def public(self) -> CostStatEmployeeRowPublic:
        return CostStatEmployeeRowPublic(
            employee_id=self.employee_id,
            employee_no=self.employee_no,
            employee_name=self.employee_name,
            dept_code=self.dept_code,
            dept_name=self.dept_name,
            position_name=self.position_name,
            cost_org_id=self.cost_org_id,
            cost_org_name=self.cost_org_name,
            cost_org_path=[node.public() for node in self.path],
            gross=amount_text(self.amounts.gross),
            social_this=amount_text(self.amounts.social_this),
            tax=amount_text(self.amounts.tax),
            net=amount_text(self.amounts.net),
        )


@dataclass(slots=True)
class _Node:
    id: uuid.UUID
    code: str
    name: str
    parent_id: uuid.UUID | None
    frozen: bool
    headcount: int = 0
    amounts: _Amounts = field(default_factory=_Amounts)


@dataclass(frozen=True, slots=True)
class _Source:
    month_public: PayrollMonthPublic
    month_row: PayrollMonth | None
    snapshot: PayrollMonthSnapshot | None
    success_run_id: uuid.UUID | None
    data_source: CostStatsDataSource


def _decimal(raw: Any) -> Decimal:
    if raw is None:
        return Decimal("0")
    try:
        return Decimal(str(raw))
    except ArithmeticError, ValueError:
        return Decimal("0")


def _amounts_from_raw(values: Mapping[str, Any]) -> _Amounts:
    return _Amounts(
        gross=_decimal(values.get("gross")),
        social_this=_decimal(values.get("social_this")),
        tax=_decimal(values.get("tax")),
        net=_decimal(values.get("net")),
    )


def _parse_path(raw: Any) -> tuple[_PathNode, ...]:
    if not isinstance(raw, list):
        return ()
    nodes: list[_PathNode] = []
    for item in raw:
        if not isinstance(item, Mapping):
            continue
        try:
            nodes.append(
                _PathNode(
                    id=uuid.UUID(str(item["id"])),
                    code=str(item["code"]),
                    name=str(item["name"]),
                )
            )
        except KeyError, ValueError, TypeError:
            continue
    return tuple(nodes)


def _current_value_rows(
    session: Session, result_ids: list[uuid.UUID]
) -> dict[uuid.UUID, dict[str, Decimal]]:
    if not result_ids:
        return {}
    grouped: dict[uuid.UUID, dict[str, Decimal]] = {}
    rows = session.exec(
        select(PayrollResultValue, SalaryFieldDef)
        .join(
            SalaryFieldDef,
            col(PayrollResultValue.field_def_id) == col(SalaryFieldDef.id),
        )
        .where(
            col(PayrollResultValue.result_id).in_(result_ids),
            col(SalaryFieldDef.field_key).in_(AMOUNT_KEYS),
        )
    ).all()
    for value, field_def in rows:
        grouped.setdefault(value.result_id, {})[field_def.field_key] = value.value
    return grouped


def _current_stats_entries(
    session: Session, company_id: uuid.UUID, month_row: PayrollMonth
) -> list[_StatEntry]:
    results = list(
        session.exec(
            select(PayrollResult).where(
                col(PayrollResult.payroll_month_id) == month_row.id,
                col(PayrollResult.company_id) == company_id,
            )
        ).all()
    )
    if not results:
        return []
    values = _current_value_rows(session, [result.id for result in results])
    return [
        _StatEntry(
            path=_parse_path(result.cost_org_path),
            amounts=_amounts_from_raw(values.get(result.id, {})),
        )
        for result in results
    ]


def _snapshot_company_name(payload: Mapping[str, Any]) -> str | None:
    """The company name frozen in the paid snapshot, when present."""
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


def _paid_stats_entries(payload: Mapping[str, Any]) -> list[_StatEntry]:
    raw_results = payload.get("results")
    if not isinstance(raw_results, list):
        return []
    entries: list[_StatEntry] = []
    for raw in raw_results:
        if not isinstance(raw, Mapping):
            continue
        raw_fields = raw.get("fields")
        values: dict[str, Any] = {}
        if isinstance(raw_fields, Mapping):
            for key in AMOUNT_KEYS:
                entry = raw_fields.get(key)
                if isinstance(entry, Mapping):
                    values[key] = entry.get("value")
        entries.append(
            _StatEntry(
                path=_parse_path(raw.get("cost_org_path")),
                amounts=_amounts_from_raw(values),
            )
        )
    return entries


def _current_centers(
    session: Session, company_id: uuid.UUID
) -> dict[uuid.UUID, CostCenter]:
    rows = session.exec(
        select(CostCenter).where(col(CostCenter.company_id) == company_id)
    ).all()
    return {row.id: row for row in rows}


def _included_ancestor(
    current: Mapping[uuid.UUID, CostCenter],
    parent_id: uuid.UUID | None,
    nodes: Mapping[uuid.UUID, _Node],
) -> uuid.UUID | None:
    """Attach a zero row to the nearest ancestor that is part of the tree."""
    seen: set[uuid.UUID] = set()
    while parent_id is not None:
        if parent_id in nodes:
            return parent_id
        if parent_id in seen:
            return None
        seen.add(parent_id)
        parent = current.get(parent_id)
        parent_id = parent.parent_id if parent is not None else None
    return None


def _budget_state(
    gross: Decimal, budget: Decimal | None, warn_pct: int | None
) -> tuple[Decimal | None, CostBudgetStatus]:
    if budget is None or budget <= 0:
        return None, "none"
    rate = gross / budget * 100
    if rate >= 100:
        return rate, "over"
    if warn_pct is not None and rate >= warn_pct:
        return rate, "warn"
    return rate, "normal"


def _rate_text(rate: Decimal | None) -> str | None:
    if rate is None:
        return None
    return format(rate.quantize(RATE_QUANTUM, rounding=ROUND_HALF_UP), "f")


def _totals(
    entries: list[_StatEntry],
) -> _Amounts:
    total = _Amounts()
    for entry in entries:
        total.add(entry.amounts)
    return total


def _build_tree(
    entries: list[_StatEntry],
    current: Mapping[uuid.UUID, CostCenter],
) -> tuple[
    list[CostStatsRowPublic],
    CostStatsUnassignedPublic | None,
    CostStatsCompanyKpisPublic,
]:
    nodes: dict[uuid.UUID, _Node] = {}
    for entry in entries:
        parent_id: uuid.UUID | None = None
        for step in entry.path:
            node = nodes.get(step.id)
            if node is None:
                node = _Node(
                    id=step.id,
                    code=step.code,
                    name=step.name,
                    parent_id=parent_id,
                    frozen=True,
                )
                nodes[step.id] = node
            node.headcount += 1
            node.amounts.add(entry.amounts)
            parent_id = step.id

    # Current active centers without results are zero rows at their current
    # position. Inactive centers without results stay hidden; deleted centers
    # only ever appear through a frozen path.
    for center in current.values():
        if center.id in nodes or not center.is_active:
            continue
        nodes[center.id] = _Node(
            id=center.id,
            code=center.cost_org_code,
            name=center.cost_org_name,
            parent_id=center.parent_id,
            frozen=False,
        )

    for node in nodes.values():
        if node.frozen:
            continue
        node.parent_id = _included_ancestor(current, node.parent_id, nodes)

    children: dict[uuid.UUID, list[uuid.UUID]] = {node_id: [] for node_id in nodes}
    roots: list[uuid.UUID] = []
    for node in nodes.values():
        if node.parent_id is not None and node.parent_id in nodes:
            children[node.parent_id].append(node.id)
        else:
            roots.append(node.id)

    def sort_key(node_id: uuid.UUID) -> tuple[int, int, str]:
        center = current.get(node_id)
        if center is None:
            return (1, 0, nodes[node_id].code)
        return (0, center.order_no, nodes[node_id].code)

    roots.sort(key=sort_key)
    for node_children in children.values():
        node_children.sort(key=sort_key)

    rows: list[CostStatsRowPublic] = []

    def visit(node_id: uuid.UUID, level: int) -> None:
        node = nodes[node_id]
        center = current.get(node_id)
        budget = center.budget if center is not None else None
        warn_pct = center.warn_pct if center is not None else None
        rate, status = _budget_state(node.amounts.gross, budget, warn_pct)
        gross, social_this, tax, net = node.amounts.values
        rows.append(
            CostStatsRowPublic(
                cost_org_id=node.id,
                cost_org_code=node.code,
                cost_org_name=node.name,
                parent_id=node.parent_id,
                level=level,
                headcount=node.headcount,
                gross=amount_text(gross),
                social_this=amount_text(social_this),
                tax=amount_text(tax),
                net=amount_text(net),
                budget=(amount_text(budget) if budget is not None else None),
                warn_pct=warn_pct,
                execution_rate=_rate_text(rate),
                status=status,
                is_active=center.is_active if center is not None else False,
                is_deleted=center is None,
                budget_uncovered=(
                    level == 1
                    and node.amounts.gross > 0
                    and (budget is None or budget <= 0)
                ),
            )
        )
        for child_id in children[node_id]:
            visit(child_id, level + 1)

    for root_id in roots:
        visit(root_id, 1)

    unassigned_entries = [entry for entry in entries if not entry.path]
    unassigned: CostStatsUnassignedPublic | None = None
    if unassigned_entries:
        amounts = _totals(unassigned_entries)
        unassigned = CostStatsUnassignedPublic(
            headcount=len(unassigned_entries),
            gross=amount_text(amounts.gross),
            social_this=amount_text(amounts.social_this),
            tax=amount_text(amounts.tax),
            net=amount_text(amounts.net),
        )

    total = _totals(entries)
    root_rows = [row for row in rows if row.level == 1]
    # Company budget is the sum of every current root budget (parent_id IS
    # NULL), including an inactive root hidden from the row set. Deleted
    # centers have no current configuration and contribute nothing.
    company_budget = sum(
        (center.budget for center in current.values() if center.parent_id is None),
        Decimal("0"),
    )
    root_gross = sum((Decimal(row.gross) for row in root_rows), Decimal("0"))
    company_rate = (
        _rate_text(root_gross / company_budget * 100) if company_budget > 0 else None
    )
    over_count = sum(1 for row in rows if row.status == "over")
    warn_count = sum(1 for row in rows if row.status == "warn")
    uncovered_root_count = sum(1 for row in root_rows if row.budget_uncovered)
    kpis = CostStatsCompanyKpisPublic(
        headcount=len(entries),
        gross=amount_text(total.gross),
        social_this=amount_text(total.social_this),
        tax=amount_text(total.tax),
        net=amount_text(total.net),
        budget=amount_text(company_budget),
        execution_rate=company_rate,
        alert_count=over_count + warn_count,
        over_count=over_count,
        warn_count=warn_count,
        uncovered_root_count=uncovered_root_count,
    )
    return rows, unassigned, kpis


def _empty_kpis() -> CostStatsCompanyKpisPublic:
    return CostStatsCompanyKpisPublic(
        headcount=0,
        gross="0.00",
        social_this="0.00",
        tax="0.00",
        net="0.00",
        budget=None,
        execution_rate=None,
    )


def _resolve_source(session: Session, *, company_id: uuid.UUID, month: date) -> _Source:
    month_public = month_service.get_month(session, company_id=company_id, month=month)
    month_row = month_state.existing_month(session, company_id, month)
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
    if month_row is None:
        data_source: CostStatsDataSource = "none"
    elif month_row.status is PayrollMonthStatus.PAID:
        data_source = "snapshot" if snapshot is not None else "none"
    elif success_run is not None:
        data_source = "current"
    else:
        data_source = "none"
    return _Source(
        month_public=month_public,
        month_row=month_row,
        snapshot=snapshot,
        success_run_id=success_run.id if success_run is not None else None,
        data_source=data_source,
    )


def build_cost_stats(
    session: Session, *, company_id: uuid.UUID, month: date
) -> CostStatsPublic:
    """Build the cost tree, unassigned row, and company KPIs for one month."""
    company = get_company_or_404(session, company_id)
    month_start = month.replace(day=1)
    source = _resolve_source(session, company_id=company_id, month=month_start)
    data_source = source.data_source
    entries: list[_StatEntry] = []
    if data_source == "snapshot" and source.snapshot is not None:
        entries = _paid_stats_entries(
            source.snapshot.payload
            if isinstance(source.snapshot.payload, Mapping)
            else {}
        )
    elif data_source == "current" and source.month_row is not None:
        entries = _current_stats_entries(session, company_id, source.month_row)

    if data_source == "none":
        rows: list[CostStatsRowPublic] = []
        unassigned: CostStatsUnassignedPublic | None = None
        kpis = _empty_kpis()
    else:
        rows, unassigned, kpis = _build_tree(
            entries, _current_centers(session, company_id)
        )

    month_public = source.month_public
    needs_recalc = data_source == "current" and (
        month_public.needs_recalc or month_public.status is PayrollMonthStatus.DRAFT
    )
    company_name = company.company_name
    if data_source == "snapshot" and source.snapshot is not None:
        payload = (
            source.snapshot.payload
            if isinstance(source.snapshot.payload, Mapping)
            else {}
        )
        company_name = _snapshot_company_name(payload) or company_name
    return CostStatsPublic(
        company_id=company_id,
        company_name=company_name,
        month=month_start.strftime("%Y-%m"),
        status=month_public.status,
        data_source=data_source,
        snapshot_version=(
            source.snapshot.version if source.snapshot is not None else None
        ),
        paid_at=(
            source.snapshot.paid_at
            if data_source == "snapshot" and source.snapshot is not None
            else None
        ),
        calc_run_id=(source.success_run_id if data_source == "current" else None),
        needs_recalc=needs_recalc,
        latest_run_failed=(data_source == "current" and month_public.latest_run_failed),
        config_stale=(data_source == "current" and month_public.config_stale),
        generated_at=datetime.now(SHANGHAI),
        data=rows,
        unassigned=unassigned,
        company_kpis=kpis,
    )


def _current_drill_rows(
    session: Session,
    *,
    company_id: uuid.UUID,
    month_row: PayrollMonth,
    cost_org_id: uuid.UUID | None,
    include_descendants: bool,
    unassigned: bool,
) -> list[_DrillRow]:
    conditions = [
        col(PayrollResult.payroll_month_id) == month_row.id,
        col(PayrollResult.company_id) == company_id,
    ]
    if unassigned:
        conditions.append(col(PayrollResult.cost_org_id).is_(None))
    elif cost_org_id is not None:
        if include_descendants:
            conditions.append(
                col(PayrollResult.cost_org_path).contains([{"id": str(cost_org_id)}])
            )
        else:
            conditions.append(col(PayrollResult.cost_org_id) == cost_org_id)
    headers = list(
        session.exec(
            select(PayrollResult, Employee)
            .join(Employee, col(PayrollResult.employee_id) == col(Employee.id))
            .where(*conditions)
        ).all()
    )
    if not headers:
        return []
    values = _current_value_rows(session, [result.id for result, _employee in headers])
    return [
        _DrillRow(
            employee_id=result.employee_id,
            employee_no=employee.employee_no,
            employee_name=employee.name,
            dept_code=result.dept_code,
            dept_name=result.dept_name,
            position_name=result.position_name,
            cost_org_id=result.cost_org_id,
            cost_org_name=result.cost_org_name,
            path=_parse_path(result.cost_org_path),
            amounts=_amounts_from_raw(values.get(result.id, {})),
        )
        for result, employee in headers
    ]


def _paid_drill_rows(
    payload: Mapping[str, Any],
    *,
    cost_org_id: uuid.UUID | None,
    include_descendants: bool,
    unassigned: bool,
) -> list[_DrillRow]:
    raw_results = payload.get("results")
    if not isinstance(raw_results, list):
        return []
    rows: list[_DrillRow] = []
    for raw in raw_results:
        if not isinstance(raw, Mapping):
            continue
        path = _parse_path(raw.get("cost_org_path"))
        if unassigned:
            if path:
                continue
        elif cost_org_id is not None:
            if include_descendants:
                if not any(node.id == cost_org_id for node in path):
                    continue
            elif str(raw.get("cost_org_id")) != str(cost_org_id):
                continue
        raw_fields = raw.get("fields")
        values: dict[str, Any] = {}
        if isinstance(raw_fields, Mapping):
            for key in AMOUNT_KEYS:
                entry = raw_fields.get(key)
                if isinstance(entry, Mapping):
                    values[key] = entry.get("value")
        raw_cost_org_id = raw.get("cost_org_id")
        try:
            row_cost_org_id = (
                uuid.UUID(str(raw_cost_org_id)) if raw_cost_org_id is not None else None
            )
        except ValueError:
            row_cost_org_id = None
        rows.append(
            _DrillRow(
                employee_id=uuid.UUID(str(raw["employee_id"])),
                employee_no=str(raw.get("employee_no", "")),
                employee_name=str(raw.get("employee_name", "")),
                dept_code=str(raw.get("dept_code", "")),
                dept_name=str(raw.get("dept_name", "")),
                position_name=str(raw.get("position_name", "")),
                cost_org_id=row_cost_org_id,
                cost_org_name=raw.get("cost_org_name"),
                path=path,
                amounts=_amounts_from_raw(values),
            )
        )
    return rows


def _drill_totals(rows: list[_DrillRow]) -> CostStatEmployeeTotalsPublic:
    total = _Amounts()
    for row in rows:
        total.add(row.amounts)
    return CostStatEmployeeTotalsPublic(
        headcount=len(rows),
        gross=amount_text(total.gross),
        social_this=amount_text(total.social_this),
        tax=amount_text(total.tax),
        net=amount_text(total.net),
    )


def list_cost_stat_employees(
    session: Session,
    *,
    company_id: uuid.UUID,
    month: date,
    cost_org_id: uuid.UUID | None,
    include_descendants: bool,
    unassigned: bool,
    skip: int,
    limit: int,
) -> CostStatEmployeesPublic:
    """List employees in one cost center and its descendants for the month."""
    get_company_or_404(session, company_id)
    if unassigned and cost_org_id is not None:
        raise DomainError(PayrollErrorCode.INVALID_REFERENCE, FILTER_CONFLICT_MESSAGE)
    month_start = month.replace(day=1)
    source = _resolve_source(session, company_id=company_id, month=month_start)
    rows: list[_DrillRow] = []
    if source.data_source == "snapshot" and source.snapshot is not None:
        rows = _paid_drill_rows(
            source.snapshot.payload
            if isinstance(source.snapshot.payload, Mapping)
            else {},
            cost_org_id=cost_org_id,
            include_descendants=include_descendants,
            unassigned=unassigned,
        )
    elif source.data_source == "current" and source.month_row is not None:
        rows = _current_drill_rows(
            session,
            company_id=company_id,
            month_row=source.month_row,
            cost_org_id=cost_org_id,
            include_descendants=include_descendants,
            unassigned=unassigned,
        )
    rows.sort(key=lambda row: row.employee_no)
    page = rows[skip : skip + limit]
    return CostStatEmployeesPublic(
        company_id=company_id,
        month=month_start.strftime("%Y-%m"),
        status=source.month_public.status,
        data_source=source.data_source,
        snapshot_version=(
            source.snapshot.version if source.snapshot is not None else None
        ),
        calc_run_id=(
            source.success_run_id if source.data_source == "current" else None
        ),
        data=[row.public() for row in page],
        count=len(rows),
        totals=_drill_totals(rows),
    )


__all__ = [
    "AMOUNT_KEYS",
    "build_cost_stats",
    "list_cost_stat_employees",
]
