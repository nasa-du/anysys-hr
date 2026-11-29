"""Payroll result list, detail, and payroll-detail Excel (spec 9 and 12.3.11).

The list follows ADR-0012's in-memory pivot: SQL selects the result headers
for the month, one query loads every value for the filtered set, and Python
filters, sorts, totals, and paginates. Paid months aggregate the latest paid
snapshot payload directly, freezing labels, order, visibility, and values.

The detail endpoint explains one employee's numbers: the attribution and
attendance source snapshots, the producing run metadata, each field's source,
effective formula, fixed value or composition column, one-level dependency
and parameter values, the five consistency checks, and the run's warnings.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from functools import cmp_to_key
from typing import Any, Literal

from sqlalchemy import ColumnElement, or_
from sqlmodel import Session, col, select

from app.core.errors import DomainError
from app.enums import (
    PayrollExportStatus,
    PayrollExportType,
    PayrollMonthStatus,
    PayrollResultSource,
    SalaryFieldCalcMode,
    SalaryFieldCategory,
)
from app.models import (
    Department,
    Employee,
    PayrollCalcRun,
    PayrollExport,
    PayrollGlobalParam,
    PayrollMonth,
    PayrollMonthSnapshot,
    PayrollResult,
    PayrollResultValue,
    SalaryFieldDef,
    User,
    get_datetime_utc,
)
from app.schemas_payroll.results import (
    PayrollAttendanceSourcePublic,
    PayrollFieldMetaPublic,
    PayrollResultAttributionPublic,
    PayrollResultCompositionPublic,
    PayrollResultConsistencyPublic,
    PayrollResultDependencyPublic,
    PayrollResultDetailPublic,
    PayrollResultEmployeePublic,
    PayrollResultFieldPublic,
    PayrollResultParameterPublic,
    PayrollResultPathNodePublic,
    PayrollResultReasonPublic,
    PayrollResultRowPublic,
    PayrollResultRunPublic,
    PayrollResultsPublic,
    PayrollResultTotalsPublic,
    PayrollResultWarningPublic,
)
from app.services.companies import get_company_or_404
from app.services.payroll import month_state
from app.services.payroll import months as month_service
from app.services.payroll import snapshot as snapshot_service
from app.services.payroll.calc import context
from app.services.payroll.calc.contracts import ConfigContract, decimal_text
from app.services.payroll.calc.kernel import TOTAL_FIELD_KEYS
from app.services.payroll.common import SHANGHAI, amount_text, user_display_name
from app.services.payroll.errors import PAYROLL_ERROR_MESSAGES, PayrollErrorCode
from app.services.payroll.export_render import (
    PAYROLL_DETAIL_TEMPLATE_VERSION,
    ExcelColumn,
    ExcelRow,
    content_disposition,
    payroll_detail_ascii_filename,
    payroll_detail_filename,
    render_payroll_detail_xlsx,
)
from app.services.payroll.formula.catalog import (
    COMPOSITION_INPUT_KEYS,
    COMPOSITION_INPUT_LABELS,
    WORKDAY_PARAMETER_LABELS,
    FieldCatalog,
    field_format,
)
from app.services.payroll.formula.dependencies import consistency_check_results
from app.services.payroll.formula.errors import FormulaError
from app.services.payroll.formula.validation import compile_formula

MAX_EXPORT_ROWS = 10_000

MONTH_STATUS_LABELS: dict[PayrollMonthStatus, str] = {
    PayrollMonthStatus.DRAFT: "草稿",
    PayrollMonthStatus.CALCULATED: "已核算",
    PayrollMonthStatus.CONFIRMED: "已确认",
    PayrollMonthStatus.PAID: "已发放",
}

REASON_MESSAGES: dict[str, str] = {
    "no_month": "该薪资月份尚无记录",
    "no_successful_run": "该薪资月份尚无成功核算结果，请先完成核算",
    "input_stale": "核算后薪资输入已变更，请重新核算",
    "attendance_missing": "核算后考勤月缺失，请先完成考勤月结",
    "attendance_unlocked": "核算后考勤月未锁定，请先锁定考勤",
    "attendance_changed": "核算后考勤锁定快照已变化，请重新核算",
    "scope_stale": "核算员工范围已变化，请重新核算",
    "config_stale": "薪资配置已更新，请重新核算",
    "latest_run_failed": "最近一次核算失败，当前展示上次成功结果",
}

SORTABLE_ATTRIBUTION_KEYS = frozenset(
    {"employee_no", "dept_code", "position_code", "cost_org_code"}
)

ResultDataSource = Literal["current", "snapshot", "none"]


@dataclass(frozen=True, slots=True)
class ResultFilters:
    dept_id: uuid.UUID | None = None
    position_id: uuid.UUID | None = None
    cost_org_id: uuid.UUID | None = None
    include_descendants: bool = True
    unassigned: bool = False
    keyword: str | None = None
    sort: str | None = None

    def __post_init__(self) -> None:
        if self.unassigned and self.cost_org_id is not None:
            raise DomainError(
                PayrollErrorCode.INVALID_REFERENCE,
                "不能同时筛选成本中心和未分配",
            )

    def payload(self) -> dict[str, Any]:
        data: dict[str, Any] = {}
        if self.dept_id is not None:
            data["dept_id"] = str(self.dept_id)
        if self.position_id is not None:
            data["position_id"] = str(self.position_id)
        if self.cost_org_id is not None:
            data["cost_org_id"] = str(self.cost_org_id)
            data["include_descendants"] = self.include_descendants
        if self.unassigned:
            data["unassigned"] = True
        if self.keyword is not None and self.keyword.strip():
            data["keyword"] = self.keyword.strip()
        if self.sort is not None and self.sort != "employee_no":
            data["sort"] = self.sort
        return data

    def digest(self) -> str:
        raw = json.dumps(self.payload(), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class _ResultRow:
    result_id: uuid.UUID
    employee_id: uuid.UUID
    employee_no: str
    employee_name: str
    attribution: PayrollResultAttributionPublic
    values: dict[str, str]

    def attribution_value(self, key: str) -> str | None:
        if key == "employee_no":
            return self.employee_no
        if key == "dept_code":
            return self.attribution.dept_code
        if key == "position_code":
            return self.attribution.position_code
        if key == "cost_org_code":
            return self.attribution.cost_org_code
        return None


@dataclass(frozen=True, slots=True)
class _FilteredSet:
    rows: list[_ResultRow]
    fields: list[PayrollFieldMetaPublic]
    data_source: ResultDataSource
    snapshot: PayrollMonthSnapshot | None
    success_run: PayrollCalcRun | None


def _path_public(raw: Any) -> list[PayrollResultPathNodePublic]:
    nodes: list[PayrollResultPathNodePublic] = []
    if not isinstance(raw, list):
        return nodes
    for item in raw:
        if not isinstance(item, Mapping):
            continue
        try:
            nodes.append(
                PayrollResultPathNodePublic(
                    id=item["id"], code=str(item["code"]), name=str(item["name"])
                )
            )
        except KeyError, ValueError, TypeError:
            continue
    return nodes


def _attribution_from_result(result: PayrollResult) -> PayrollResultAttributionPublic:
    return PayrollResultAttributionPublic(
        dept_id=result.dept_id,
        dept_code=result.dept_code,
        dept_name=result.dept_name,
        dept_path=_path_public(result.dept_path),
        position_id=result.position_id,
        position_code=result.position_code,
        position_name=result.position_name,
        cost_org_id=result.cost_org_id,
        cost_org_code=result.cost_org_code,
        cost_org_name=result.cost_org_name,
        cost_org_path=_path_public(result.cost_org_path),
        calc_scheme_id=result.calc_scheme_id,
    )


def _attribution_from_payload(raw: Mapping[str, Any]) -> PayrollResultAttributionPublic:
    return PayrollResultAttributionPublic(
        dept_id=raw["dept_id"],
        dept_code=str(raw["dept_code"]),
        dept_name=str(raw["dept_name"]),
        dept_path=_path_public(raw.get("dept_path")),
        position_id=raw["position_id"],
        position_code=str(raw["position_code"]),
        position_name=str(raw["position_name"]),
        cost_org_id=raw.get("cost_org_id"),
        cost_org_code=raw.get("cost_org_code"),
        cost_org_name=raw.get("cost_org_name"),
        cost_org_path=_path_public(raw.get("cost_org_path")),
        calc_scheme_id=raw["calc_scheme_id"],
    )


def _field_meta(row: SalaryFieldDef) -> PayrollFieldMetaPublic:
    return PayrollFieldMetaPublic(
        field_key=row.field_key,
        label=row.label,
        category=row.category,
        calc_mode=row.calc_mode,
        source_key=row.source_key,
        display_order=row.display_order,
        visible=row.visible,
        format=field_format(row.field_key, row.category),
    )


def _active_field_rows(session: Session) -> list[SalaryFieldDef]:
    return list(
        session.exec(
            select(SalaryFieldDef)
            .where(col(SalaryFieldDef.is_active).is_(True))
            .order_by(
                col(SalaryFieldDef.display_order).asc(),
                col(SalaryFieldDef.field_key).asc(),
            )
        ).all()
    )


def _current_fields(session: Session) -> list[PayrollFieldMetaPublic]:
    return [_field_meta(row) for row in _active_field_rows(session)]


def _month_row(
    session: Session, *, company_id: uuid.UUID, month: date
) -> PayrollMonth | None:
    return month_state.existing_month(session, company_id, month)


def _data_source(
    session: Session,
    month_row: PayrollMonth | None,
    snapshot: PayrollMonthSnapshot | None,
) -> ResultDataSource:
    if (
        month_row is not None
        and month_row.status is PayrollMonthStatus.PAID
        and snapshot is not None
    ):
        return "snapshot"
    if month_row is not None and context.last_successful_run(
        session, month_id=month_row.id
    ):
        return "current"
    return "none"


def _payload_dept_matches(raw: Mapping[str, Any], dept_id: uuid.UUID) -> bool:
    path = raw.get("dept_path")
    if not isinstance(path, list):
        return False
    return any(
        isinstance(node, Mapping) and str(node.get("id")) == str(dept_id)
        for node in path
    )


def _payload_cost_matches(
    raw: Mapping[str, Any], cost_org_id: uuid.UUID, include_descendants: bool
) -> bool:
    if not include_descendants:
        return raw.get("cost_org_id") == str(cost_org_id)
    path = raw.get("cost_org_path")
    if not isinstance(path, list):
        return False
    return any(
        isinstance(node, Mapping) and str(node.get("id")) == str(cost_org_id)
        for node in path
    )


def _keyword_matches(raw: Mapping[str, Any], keyword: str) -> bool:
    needle = keyword.casefold()
    return (
        needle in str(raw.get("employee_no", "")).casefold()
        or needle in str(raw.get("employee_name", "")).casefold()
    )


def _paid_fields(
    payload: Mapping[str, Any], result_payloads: list[Mapping[str, Any]]
) -> list[PayrollFieldMetaPublic]:
    config_fields = {
        str(item.get("field_key")): item
        for item in (payload.get("config_snapshot") or {}).get("field_defs", [])
        if isinstance(item, Mapping)
    }
    entries: dict[str, Mapping[str, Any]] = {}
    for employee in result_payloads:
        fields = employee.get("fields")
        if not isinstance(fields, Mapping):
            continue
        for field_key, entry in fields.items():
            if isinstance(entry, Mapping) and field_key not in entries:
                entries[str(field_key)] = entry
    metas: list[PayrollFieldMetaPublic] = []
    for field_key, entry in entries.items():
        config_field = config_fields.get(field_key)
        if config_field is None:
            continue
        category = SalaryFieldCategory(str(entry.get("category")))
        metas.append(
            PayrollFieldMetaPublic(
                field_key=field_key,
                label=str(entry.get("label", field_key)),
                category=category,
                calc_mode=SalaryFieldCalcMode(str(config_field.get("calc_mode"))),
                source_key=config_field.get("source_key"),
                display_order=int(entry.get("display_order", 0)),
                visible=bool(entry.get("visible", True)),
                format=field_format(field_key, category),
            )
        )
    metas.sort(key=lambda item: (item.display_order, item.field_key))
    return metas


def _paid_filtered(
    payload: Mapping[str, Any],
    *,
    filters: ResultFilters,
    snapshot: PayrollMonthSnapshot,
) -> _FilteredSet:
    raw_results = [
        item for item in payload.get("results", []) if isinstance(item, Mapping)
    ]
    fields = _paid_fields(payload, raw_results)
    field_keys = [field.field_key for field in fields]
    keyword = filters.keyword.strip() if filters.keyword else ""
    rows: list[_ResultRow] = []
    for raw in raw_results:
        if filters.dept_id is not None and not _payload_dept_matches(
            raw, filters.dept_id
        ):
            continue
        if filters.position_id is not None and raw.get("position_id") != str(
            filters.position_id
        ):
            continue
        if filters.unassigned and raw.get("cost_org_id") is not None:
            continue
        if (
            not filters.unassigned
            and filters.cost_org_id is not None
            and not _payload_cost_matches(
                raw, filters.cost_org_id, filters.include_descendants
            )
        ):
            continue
        if keyword and not _keyword_matches(raw, keyword):
            continue
        raw_fields = raw.get("fields")
        values: dict[str, str] = {}
        if isinstance(raw_fields, Mapping):
            for field_key in field_keys:
                entry = raw_fields.get(field_key)
                if isinstance(entry, Mapping):
                    values[field_key] = str(entry.get("value", ""))
        rows.append(
            _ResultRow(
                result_id=uuid.UUID(str(raw["result_id"])),
                employee_id=uuid.UUID(str(raw["employee_id"])),
                employee_no=str(raw.get("employee_no", "")),
                employee_name=str(raw.get("employee_name", "")),
                attribution=_attribution_from_payload(raw),
                values=values,
            )
        )
    return _FilteredSet(
        rows=rows,
        fields=fields,
        data_source="snapshot",
        snapshot=snapshot,
        success_run=None,
    )


def _current_filtered(
    session: Session,
    *,
    company_id: uuid.UUID,
    month_row: PayrollMonth,
    filters: ResultFilters,
    success_run: PayrollCalcRun,
) -> _FilteredSet:
    conditions: list[ColumnElement[bool]] = [
        col(PayrollResult.payroll_month_id) == month_row.id,
        col(PayrollResult.company_id) == company_id,
    ]
    if filters.dept_id is not None:
        conditions.append(
            col(PayrollResult.dept_path).contains([{"id": str(filters.dept_id)}])
        )
    if filters.position_id is not None:
        conditions.append(col(PayrollResult.position_id) == filters.position_id)
    if filters.unassigned:
        conditions.append(col(PayrollResult.cost_org_id).is_(None))
    elif filters.cost_org_id is not None:
        if filters.include_descendants:
            conditions.append(
                col(PayrollResult.cost_org_path).contains(
                    [{"id": str(filters.cost_org_id)}]
                )
            )
        else:
            conditions.append(col(PayrollResult.cost_org_id) == filters.cost_org_id)
    keyword = filters.keyword.strip() if filters.keyword else ""
    if keyword:
        pattern = f"%{keyword}%"
        conditions.append(
            or_(
                col(Employee.employee_no).ilike(pattern),
                col(Employee.name).ilike(pattern),
            )
        )

    header_query = (
        select(PayrollResult, Employee)
        .join(Employee, col(PayrollResult.employee_id) == col(Employee.id))
        .where(*conditions)
    )
    headers = list(session.exec(header_query).all())
    field_rows = _active_field_rows(session)
    fields = [_field_meta(row) for row in field_rows]
    field_keys = {row.id: row.field_key for row in field_rows}
    values_by_result = _values_for_results(
        session, [result.id for result, _ in headers], field_keys
    )
    rows: list[_ResultRow] = []
    for result, employee in headers:
        stored = values_by_result.get(result.id, {})
        values: dict[str, str] = {}
        for field in fields:
            value = stored.get(field.field_key)
            values[field.field_key] = (
                value
                if value is not None
                else snapshot_service.present_value_for(
                    field.field_key, field.category, Decimal("0")
                )
            )
        rows.append(
            _ResultRow(
                result_id=result.id,
                employee_id=result.employee_id,
                employee_no=employee.employee_no,
                employee_name=employee.name,
                attribution=_attribution_from_result(result),
                values=values,
            )
        )
    return _FilteredSet(
        rows=rows,
        fields=fields,
        data_source="current",
        snapshot=None,
        success_run=success_run,
    )


def _values_for_results(
    session: Session,
    result_ids: list[uuid.UUID],
    field_keys: Mapping[uuid.UUID, str],
) -> dict[uuid.UUID, dict[str, str]]:
    if not result_ids:
        return {}
    grouped: dict[uuid.UUID, dict[str, str]] = {}
    rows = session.exec(
        select(PayrollResultValue, SalaryFieldDef)
        .join(
            SalaryFieldDef,
            col(PayrollResultValue.field_def_id) == col(SalaryFieldDef.id),
        )
        .where(col(PayrollResultValue.result_id).in_(result_ids))
    ).all()
    for value, field_def in rows:
        field_key = field_keys.get(field_def.id)
        if field_key is None:
            continue
        grouped.setdefault(value.result_id, {})[field_key] = (
            snapshot_service.present_value_for(
                field_def.field_key, field_def.category, value.value
            )
        )
    return grouped


def _empty_filtered(session: Session) -> _FilteredSet:
    return _FilteredSet(
        rows=[],
        fields=_current_fields(session),
        data_source="none",
        snapshot=None,
        success_run=None,
    )


def _reasons(
    month: Any, data_source: ResultDataSource
) -> list[PayrollResultReasonPublic]:
    if data_source == "snapshot":
        return []
    codes: list[str] = []
    if data_source == "none":
        codes.append("no_month" if not month.exists else "no_successful_run")
    else:
        if month.input_stale:
            codes.append("input_stale")
        if month.attendance_status == "missing":
            codes.append("attendance_missing")
        elif month.attendance_status == "unlocked":
            codes.append("attendance_unlocked")
        elif month.attendance_status == "changed":
            codes.append("attendance_changed")
        if month.scope_stale:
            codes.append("scope_stale")
        if month.config_stale:
            codes.append("config_stale")
    if month.latest_run_failed:
        codes.append("latest_run_failed")
    ordered = list(dict.fromkeys(codes))
    return [
        PayrollResultReasonPublic(code=code, message=REASON_MESSAGES[code])
        for code in ordered
        if code in REASON_MESSAGES
    ]


def _sort_value(
    row: _ResultRow,
    key: str,
    field_map: Mapping[str, PayrollFieldMetaPublic],
) -> Decimal | str | None:
    if key in SORTABLE_ATTRIBUTION_KEYS:
        return row.attribution_value(key)
    meta = field_map.get(key)
    if meta is None:
        return None
    value = row.values.get(key)
    if value is None or value == "":
        return None
    return Decimal(value)


def _sort_rows(
    rows: list[_ResultRow],
    fields: list[PayrollFieldMetaPublic],
    *,
    sort: str | None,
) -> list[_ResultRow]:
    raw = sort or "employee_no"
    descending = raw.startswith("-")
    key = raw[1:] if descending else raw
    if key == "":
        key = "employee_no"
        descending = False
    field_map = {field.field_key: field for field in fields}
    if key not in SORTABLE_ATTRIBUTION_KEYS:
        meta = field_map.get(key)
        if meta is None or not meta.visible:
            raise DomainError(
                PayrollErrorCode.INVALID_REFERENCE, "排序字段不存在或不可见"
            )

    def compare(left: _ResultRow, right: _ResultRow) -> int:
        left_value = _sort_value(left, key, field_map)
        right_value = _sort_value(right, key, field_map)
        if left_value is None and right_value is None:
            result = 0
        elif left_value is None:
            result = 1
        elif right_value is None:
            result = -1
        elif isinstance(left_value, Decimal) and isinstance(right_value, Decimal):
            result = (left_value > right_value) - (left_value < right_value)
            if descending:
                result = -result
        else:
            left_text = str(left_value)
            right_text = str(right_value)
            result = (left_text > right_text) - (left_text < right_text)
            if descending:
                result = -result
        if result != 0:
            return result
        return (left.employee_no > right.employee_no) - (
            left.employee_no < right.employee_no
        )

    return sorted(rows, key=cmp_to_key(compare))


def _totals(
    rows: list[_ResultRow], fields: list[PayrollFieldMetaPublic]
) -> PayrollResultTotalsPublic:
    values: dict[str, str] = {}
    for field in fields:
        if not field.visible:
            continue
        total = Decimal("0")
        for row in rows:
            raw = row.values.get(field.field_key)
            if raw:
                total += Decimal(raw)
        values[field.field_key] = snapshot_service.present_value_for(
            field.field_key, field.category, total
        )
    return PayrollResultTotalsPublic(employee_count=len(rows), values=values)


def _filtered_set(
    session: Session,
    *,
    company_id: uuid.UUID,
    month: date,
    filters: ResultFilters,
) -> _FilteredSet:
    month_row = _month_row(session, company_id=company_id, month=month)
    snapshot = (
        snapshot_service.latest_snapshot(session, month_row.id)
        if month_row is not None
        else None
    )
    data_source = _data_source(session, month_row, snapshot)
    if data_source == "snapshot" and snapshot is not None and month_row is not None:
        return _paid_filtered(
            snapshot.payload,
            filters=filters,
            snapshot=snapshot,
        )
    if data_source == "current" and month_row is not None:
        success_run = context.last_successful_run(session, month_id=month_row.id)
        if success_run is not None:
            return _current_filtered(
                session,
                company_id=company_id,
                month_row=month_row,
                filters=filters,
                success_run=success_run,
            )
    return _empty_filtered(session)


def list_results(
    session: Session,
    *,
    company_id: uuid.UUID,
    month: date,
    filters: ResultFilters,
    skip: int,
    limit: int,
) -> PayrollResultsPublic:
    """Return one page of the payroll list plus whole-set totals."""
    get_company_or_404(session, company_id)
    month_start = month.replace(day=1)
    month_public = month_service.get_month(
        session, company_id=company_id, month=month_start
    )
    filtered = _filtered_set(
        session,
        company_id=company_id,
        month=month_start,
        filters=filters,
    )
    ordered = _sort_rows(filtered.rows, filtered.fields, sort=filters.sort)
    page = ordered[skip : skip + limit]
    return PayrollResultsPublic(
        data=[
            PayrollResultRowPublic(
                result_id=row.result_id,
                employee=PayrollResultEmployeePublic(
                    employee_id=row.employee_id,
                    employee_no=row.employee_no,
                    employee_name=row.employee_name,
                ),
                attribution=row.attribution,
                values=row.values,
            )
            for row in page
        ],
        count=len(ordered),
        fields=filtered.fields,
        totals=_totals(ordered, filtered.fields),
        month=month_public,
        data_source=filtered.data_source,
        snapshot_version=(
            filtered.snapshot.version if filtered.snapshot is not None else None
        ),
        reasons=_reasons(month_public, filtered.data_source),
    )


def _run_public(run: PayrollCalcRun) -> PayrollResultRunPublic:
    return PayrollResultRunPublic(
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
    )


def _attendance_public(raw: Any) -> PayrollAttendanceSourcePublic:
    if not isinstance(raw, Mapping):
        return PayrollAttendanceSourcePublic(values={})
    return PayrollAttendanceSourcePublic.model_validate(dict(raw))


def _field_lookup(
    fields: list[PayrollFieldMetaPublic],
) -> dict[str, PayrollFieldMetaPublic]:
    return {field.field_key: field for field in fields}


def _composition_public(
    position: Any, source_key: str | None
) -> PayrollResultCompositionPublic | None:
    if position is None or source_key is None:
        return None
    composition = position.composition
    if source_key not in composition.amounts:
        return None
    return PayrollResultCompositionPublic(
        comp_id=composition.id,
        comp_code=composition.comp_code,
        comp_name=composition.comp_name,
        version_no=composition.version_no,
        source_column=source_key,
        source_label=COMPOSITION_INPUT_LABELS.get(source_key, source_key),
        amount=amount_text(composition.amounts[source_key]),
    )


def _dependency_publics(
    *,
    formula: str | None,
    field_key: str,
    catalog: FieldCatalog,
    position: Any,
    global_params: Mapping[str, Decimal],
    global_param_labels: Mapping[str, str],
    values: Mapping[str, Decimal],
    field_metas: Mapping[str, PayrollFieldMetaPublic],
) -> tuple[list[PayrollResultDependencyPublic], list[PayrollResultParameterPublic]]:
    if formula is None:
        return [], []
    try:
        compiled = compile_formula(formula, field_key=field_key, catalog=catalog)
    except FormulaError:
        return [], []
    dependencies: list[PayrollResultDependencyPublic] = []
    for key in compiled.dependencies:
        if key in COMPOSITION_INPUT_KEYS:
            amount = (
                position.composition.amounts.get(key) if position is not None else None
            )
            dependencies.append(
                PayrollResultDependencyPublic(
                    key=key,
                    label=COMPOSITION_INPUT_LABELS.get(key, key),
                    kind="composition",
                    value=amount_text(amount) if amount is not None else "",
                )
            )
            continue
        meta = field_metas.get(key) or catalog.fields_by_key.get(key)
        value = values.get(key)
        dependencies.append(
            PayrollResultDependencyPublic(
                key=key,
                label=meta.label if meta is not None else key,
                kind="field",
                value=(
                    snapshot_service.present_value_for(
                        key,
                        meta.category
                        if meta is not None
                        else SalaryFieldCategory.REFERENCE,
                        value,
                    )
                    if value is not None
                    else ""
                ),
            )
        )
    parameters: list[PayrollResultParameterPublic] = []
    workday_params = position.workday.params() if position is not None else {}
    for key in compiled.parameters:
        value = workday_params.get(key)
        if value is None:
            value = global_params.get(key)
        parameters.append(
            PayrollResultParameterPublic(
                key=key,
                label=(
                    WORKDAY_PARAMETER_LABELS.get(key)
                    or global_param_labels.get(key)
                    or key
                ),
                value=decimal_text(value) if value is not None else "",
            )
        )
    return dependencies, parameters


def _consistency_publics(
    catalog: FieldCatalog, values: Mapping[str, Decimal]
) -> list[PayrollResultConsistencyPublic]:
    try:
        results = consistency_check_results(catalog, values)
    except FormulaError:
        return []
    output: list[PayrollResultConsistencyPublic] = []
    for result in results:
        meta = catalog.fields_by_key.get(result.check)
        label = meta.label if meta is not None else result.check
        category = meta.category if meta is not None else SalaryFieldCategory.TOTAL
        output.append(
            PayrollResultConsistencyPublic(
                check=result.check,
                label=label,
                status="pass" if result.passed else "fail",
                expected=snapshot_service.present_value_for(
                    result.check, category, result.expected
                ),
                actual=snapshot_service.present_value_for(
                    result.check, category, result.actual
                ),
            )
        )
    return output


def _warning_publics(
    run: PayrollCalcRun | None, employee_id: uuid.UUID
) -> list[PayrollResultWarningPublic]:
    if run is None or not isinstance(run.summary, Mapping):
        return []
    entries = run.summary.get("warnings")
    if not isinstance(entries, list):
        return []
    output: list[PayrollResultWarningPublic] = []
    for entry in entries:
        if not isinstance(entry, Mapping):
            continue
        owner = entry.get("employee_id")
        if owner is not None and str(owner) != str(employee_id):
            continue
        code = entry.get("code")
        message = entry.get("message")
        if not isinstance(code, str) or not isinstance(message, str):
            continue
        output.append(
            PayrollResultWarningPublic(
                code=code,
                message=message,
                field_key=entry.get("field_key"),
                field_keys=[
                    str(key)
                    for key in entry.get("field_keys", [])
                    if isinstance(key, str)
                ],
                calc_scheme_id=entry.get("calc_scheme_id"),
            )
        )
    return output


def _config_for_run(run: PayrollCalcRun) -> ConfigContract:
    if run.config_snapshot:
        return ConfigContract.from_snapshot(run.config_snapshot)
    raise DomainError(
        PayrollErrorCode.NO_SUCCESSFUL_RUN,
        PAYROLL_ERROR_MESSAGES[PayrollErrorCode.NO_SUCCESSFUL_RUN],
    )


def _config_from_payload(payload: Mapping[str, Any]) -> ConfigContract | None:
    raw = payload.get("config_snapshot")
    if isinstance(raw, Mapping) and raw.get("field_defs"):
        return ConfigContract.from_snapshot(raw)
    return None


def _global_param_labels(session: Session) -> dict[str, str]:
    return {
        row.key: row.label for row in session.exec(select(PayrollGlobalParam)).all()
    }


def _field_details(
    *,
    fields: list[PayrollFieldMetaPublic],
    values: Mapping[str, Decimal],
    sources: Mapping[str, PayrollResultSource],
    produced_by: Mapping[str, uuid.UUID | None],
    config: ConfigContract,
    scheme_id: uuid.UUID,
    position_id: uuid.UUID,
    global_param_labels: Mapping[str, str],
) -> list[PayrollResultFieldPublic]:
    scheme = config.schemes.get(scheme_id)
    position = config.positions.get(position_id)
    meta_by_key = _field_lookup(fields)
    config_meta = {field.meta.field_key: field.meta for field in config.fields}
    details: list[PayrollResultFieldPublic] = []
    for field in fields:
        meta = config_meta.get(field.field_key)
        formula: str | None = None
        if field.calc_mode is SalaryFieldCalcMode.FORMULA and scheme is not None:
            formula = scheme.effective_formulas.get(field.field_key)
        dependencies, parameters = _dependency_publics(
            formula=formula,
            field_key=field.field_key,
            catalog=config.catalog,
            position=position,
            global_params=config.global_params,
            global_param_labels=global_param_labels,
            values=values,
            field_metas=meta_by_key,
        )
        composition = (
            _composition_public(position, field.source_key)
            if field.calc_mode is SalaryFieldCalcMode.PLAN
            else None
        )
        fixed = (
            meta.fixed_value
            if meta is not None and meta.fixed_value is not None
            else None
        )
        details.append(
            PayrollResultFieldPublic(
                field_key=field.field_key,
                label=field.label,
                category=field.category,
                calc_mode=field.calc_mode,
                source_key=field.source_key,
                display_order=field.display_order,
                visible=field.visible,
                format=field.format,
                value=snapshot_service.present_value_for(
                    field.field_key,
                    field.category,
                    values.get(field.field_key, Decimal("0")),
                ),
                source=sources.get(field.field_key, PayrollResultSource.FORMULA),
                produced_by_run_id=produced_by.get(field.field_key),
                formula=formula,
                fixed_value=decimal_text(fixed) if fixed is not None else None,
                composition=composition,
                dependencies=dependencies,
                parameters=parameters,
            )
        )
    return details


def _totals_from_values(values: Mapping[str, Decimal]) -> dict[str, str]:
    return {
        key: snapshot_service.present_value_for(
            key, SalaryFieldCategory.TOTAL, values.get(key, Decimal("0"))
        )
        for key in TOTAL_FIELD_KEYS
    }


def _current_detail(
    session: Session,
    *,
    company_id: uuid.UUID,
    month: date,
    employee_id: uuid.UUID,
    month_row: PayrollMonth,
    month_public: Any,
    employee: Employee,
) -> PayrollResultDetailPublic:
    result = session.exec(
        select(PayrollResult).where(
            col(PayrollResult.payroll_month_id) == month_row.id,
            col(PayrollResult.company_id) == company_id,
            col(PayrollResult.employee_id) == employee_id,
        )
    ).first()
    if result is None:
        raise DomainError(PayrollErrorCode.NOT_FOUND, "薪资结果不存在")
    run = session.get(PayrollCalcRun, result.calc_run_id)
    if run is None:
        raise DomainError(PayrollErrorCode.NOT_FOUND, "核算批次不存在")
    config = _config_for_run(run)
    field_rows = _active_field_rows(session)
    fields = [_field_meta(row) for row in field_rows]
    stored_rows = session.exec(
        select(PayrollResultValue, SalaryFieldDef)
        .join(
            SalaryFieldDef,
            col(PayrollResultValue.field_def_id) == col(SalaryFieldDef.id),
        )
        .where(col(PayrollResultValue.result_id) == result.id)
    ).all()
    # Deactivated fields keep their stored value for the run's consistency
    # checks even though the current definition no longer displays them.
    field_keys = {field_def.id: field_def.field_key for _, field_def in stored_rows}
    values: dict[str, Decimal] = {}
    sources: dict[str, PayrollResultSource] = {}
    produced: dict[str, uuid.UUID | None] = {}
    for value, field_def in stored_rows:
        field_key = field_keys.get(field_def.id)
        if field_key is None:
            continue
        values[field_key] = value.value
        sources[field_key] = value.source
        produced[field_key] = value.produced_by_run_id
    for field in fields:
        values.setdefault(field.field_key, Decimal("0"))
        sources.setdefault(field.field_key, PayrollResultSource.FORMULA)
        produced.setdefault(field.field_key, None)
    details = _field_details(
        fields=fields,
        values=values,
        sources=sources,
        produced_by=produced,
        config=config,
        scheme_id=result.calc_scheme_id,
        position_id=result.position_id,
        global_param_labels=_global_param_labels(session),
    )
    return PayrollResultDetailPublic(
        result_id=result.id,
        month=month.strftime("%Y-%m"),
        month_status=month_public.status,
        data_source="current",
        snapshot_version=None,
        employee=PayrollResultEmployeePublic(
            employee_id=employee.id,
            employee_no=employee.employee_no,
            employee_name=employee.name,
        ),
        attribution=_attribution_from_result(result),
        attendance_source=_attendance_public(result.attendance_source),
        run=_run_public(run),
        fields=details,
        totals=_totals_from_values(values),
        consistency=_consistency_publics(config.catalog, values),
        warnings=_warning_publics(run, employee_id),
    )


def _paid_detail(
    session: Session,
    *,
    month: date,
    employee_id: uuid.UUID,
    month_public: Any,
    snapshot: PayrollMonthSnapshot,
) -> PayrollResultDetailPublic:
    payload = snapshot.payload
    raw_results = [
        item for item in payload.get("results", []) if isinstance(item, Mapping)
    ]
    row = next(
        (
            item
            for item in raw_results
            if str(item.get("employee_id")) == str(employee_id)
        ),
        None,
    )
    if row is None:
        raise DomainError(PayrollErrorCode.NOT_FOUND, "薪资结果不存在")
    run = session.get(PayrollCalcRun, snapshot.calc_run_id)
    if run is None:
        raise DomainError(PayrollErrorCode.NOT_FOUND, "核算批次不存在")
    config = _config_from_payload(payload) or _config_for_run(run)
    fields = _paid_fields(payload, raw_results)
    raw_fields = row.get("fields") if isinstance(row.get("fields"), Mapping) else {}
    values: dict[str, Decimal] = {}
    sources: dict[str, PayrollResultSource] = {}
    produced: dict[str, uuid.UUID | None] = {}
    for field in fields:
        entry = (
            raw_fields.get(field.field_key) if isinstance(raw_fields, Mapping) else None
        )
        if not isinstance(entry, Mapping):
            values[field.field_key] = Decimal("0")
            sources[field.field_key] = PayrollResultSource.FORMULA
            produced[field.field_key] = None
            continue
        values[field.field_key] = Decimal(str(entry.get("value", "0")))
        try:
            sources[field.field_key] = PayrollResultSource(str(entry.get("source")))
        except ValueError:
            sources[field.field_key] = PayrollResultSource.FORMULA
        produced_id = entry.get("produced_by_run_id")
        produced[field.field_key] = uuid.UUID(str(produced_id)) if produced_id else None
    details = _field_details(
        fields=fields,
        values=values,
        sources=sources,
        produced_by=produced,
        config=config,
        scheme_id=uuid.UUID(str(row["calc_scheme_id"])),
        position_id=uuid.UUID(str(row["position_id"])),
        global_param_labels=_global_param_labels(session),
    )
    totals_raw = row.get("totals")
    totals = (
        {key: str(value) for key, value in totals_raw.items()}
        if isinstance(totals_raw, Mapping)
        else _totals_from_values(values)
    )
    return PayrollResultDetailPublic(
        result_id=row["result_id"],
        month=month.strftime("%Y-%m"),
        month_status=month_public.status,
        data_source="snapshot",
        snapshot_version=snapshot.version,
        employee=PayrollResultEmployeePublic(
            employee_id=employee_id,
            employee_no=str(row.get("employee_no", "")),
            employee_name=str(row.get("employee_name", "")),
        ),
        attribution=_attribution_from_payload(row),
        attendance_source=_attendance_public(row.get("attendance_source")),
        run=_run_public(run),
        fields=details,
        totals=totals,
        consistency=_consistency_publics(config.catalog, values),
        warnings=_warning_publics(run, employee_id),
    )


def get_result_detail(
    session: Session,
    *,
    company_id: uuid.UUID,
    month: date,
    employee_id: uuid.UUID,
) -> PayrollResultDetailPublic:
    """Explain one employee's result for the month's current data source."""
    get_company_or_404(session, company_id)
    month_start = month.replace(day=1)
    month_public = month_service.get_month(
        session, company_id=company_id, month=month_start
    )
    month_row = _month_row(session, company_id=company_id, month=month_start)
    employee = session.get(Employee, employee_id)
    if employee is None:
        raise DomainError(PayrollErrorCode.NOT_FOUND, "员工不存在")
    department = session.get(Department, employee.dept_id)
    if department is None or department.company_id != company_id:
        # Cross-company ids are indistinguishable from missing ids (12.1).
        raise DomainError(PayrollErrorCode.NOT_FOUND, "员工不存在")
    if month_row is None:
        raise DomainError(
            PayrollErrorCode.NO_SUCCESSFUL_RUN,
            PAYROLL_ERROR_MESSAGES[PayrollErrorCode.NO_SUCCESSFUL_RUN],
        )
    snapshot = snapshot_service.latest_snapshot(session, month_row.id)
    if month_row.status is PayrollMonthStatus.PAID and snapshot is not None:
        return _paid_detail(
            session,
            month=month_start,
            employee_id=employee_id,
            month_public=month_public,
            snapshot=snapshot,
        )
    if context.last_successful_run(session, month_id=month_row.id) is None:
        raise DomainError(
            PayrollErrorCode.NO_SUCCESSFUL_RUN,
            PAYROLL_ERROR_MESSAGES[PayrollErrorCode.NO_SUCCESSFUL_RUN],
        )
    return _current_detail(
        session,
        company_id=company_id,
        month=month_start,
        employee_id=employee_id,
        month_row=month_row,
        month_public=month_public,
        employee=employee,
    )


def _data_source_label(filtered: _FilteredSet) -> str:
    if filtered.snapshot is not None:
        return f"已发快照 v{filtered.snapshot.version}"
    if filtered.success_run is not None:
        return f"当前成功核算批次 {filtered.success_run.id}"
    return "无成功核算结果"


def _record_export(
    session: Session,
    *,
    company_id: uuid.UUID,
    month: date,
    filters: ResultFilters,
    actor: User,
    month_public: Any,
    snapshot: PayrollMonthSnapshot | None,
    success_run: PayrollCalcRun | None,
    employee_count: int,
    status: PayrollExportStatus,
    error_code: str | None = None,
    error_message: str | None = None,
) -> None:
    now = get_datetime_utc()
    payload = filters.payload()
    row = PayrollExport(
        company_id=company_id,
        month=month.replace(day=1),
        export_type=PayrollExportType.PAYROLL_DETAIL_XLSX,
        format="xlsx",
        mode=None,
        snapshot_id=snapshot.id if snapshot is not None else None,
        snapshot_version=snapshot.version if snapshot is not None else None,
        calc_run_id=success_run.id if success_run is not None else None,
        month_status_at_creation=month_public.status.value,
        filter=payload,
        filter_hash=filters.digest(),
        employee_count=employee_count,
        status=status,
        progress_done=employee_count if status is PayrollExportStatus.SUCCEEDED else 0,
        progress_total=employee_count,
        error_code=error_code,
        error_message=error_message,
        created_at=now,
        started_at=now,
        finished_at=now,
        operator_id=actor.id,
        operator_name=user_display_name(actor),
        template_version=PAYROLL_DETAIL_TEMPLATE_VERSION,
    )
    session.add(row)
    session.commit()


def export_payroll_detail(
    session: Session,
    *,
    company_id: uuid.UUID,
    month: date,
    filters: ResultFilters,
    actor: User,
) -> bytes:
    """Render the payroll detail workbook and write its audit row.

    A month without a successful run never yields a header-only file; it
    returns ``no_successful_run`` after recording the failed audit row.
    """
    company = get_company_or_404(session, company_id)
    month_start = month.replace(day=1)
    month_public = month_service.get_month(
        session, company_id=company_id, month=month_start
    )
    filtered = _filtered_set(
        session,
        company_id=company_id,
        month=month_start,
        filters=filters,
    )
    if filtered.data_source == "none":
        _record_export(
            session,
            company_id=company_id,
            month=month_start,
            filters=filters,
            actor=actor,
            month_public=month_public,
            snapshot=None,
            success_run=None,
            employee_count=0,
            status=PayrollExportStatus.FAILED,
            error_code=PayrollErrorCode.NO_SUCCESSFUL_RUN.value,
            error_message=PAYROLL_ERROR_MESSAGES[PayrollErrorCode.NO_SUCCESSFUL_RUN],
        )
        raise DomainError(
            PayrollErrorCode.NO_SUCCESSFUL_RUN,
            PAYROLL_ERROR_MESSAGES[PayrollErrorCode.NO_SUCCESSFUL_RUN],
        )
    ordered = _sort_rows(filtered.rows, filtered.fields, sort=filters.sort)
    if len(ordered) > MAX_EXPORT_ROWS:
        _record_export(
            session,
            company_id=company_id,
            month=month_start,
            filters=filters,
            actor=actor,
            month_public=month_public,
            snapshot=filtered.snapshot,
            success_run=filtered.success_run,
            employee_count=len(ordered),
            status=PayrollExportStatus.FAILED,
            error_code=PayrollErrorCode.BATCH_TOO_LARGE.value,
            error_message=PAYROLL_ERROR_MESSAGES[PayrollErrorCode.BATCH_TOO_LARGE],
        )
        raise DomainError(
            PayrollErrorCode.BATCH_TOO_LARGE,
            PAYROLL_ERROR_MESSAGES[PayrollErrorCode.BATCH_TOO_LARGE],
        )
    visible_fields = [field for field in filtered.fields if field.visible]
    columns = [
        ExcelColumn(field_key=field.field_key, label=field.label, format=field.format)
        for field in visible_fields
    ]
    excel_rows = [
        ExcelRow(
            employee_no=row.employee_no,
            employee_name=row.employee_name,
            dept_name=row.attribution.dept_name,
            position_name=row.attribution.position_name,
            values=tuple(
                Decimal(row.values[field.field_key])
                if row.values.get(field.field_key) not in (None, "")
                else None
                for field in visible_fields
            ),
        )
        for row in ordered
    ]
    note_rows = [
        ("公司", company.company_name),
        ("月份", month_start.strftime("%Y-%m")),
        ("状态", MONTH_STATUS_LABELS[month_public.status]),
        ("数据源", _data_source_label(filtered)),
        ("生成时间", datetime.now(SHANGHAI).strftime("%Y-%m-%d %H:%M:%S")),
        ("模板版本", PAYROLL_DETAIL_TEMPLATE_VERSION),
    ]
    try:
        content = render_payroll_detail_xlsx(
            rows=excel_rows, columns=columns, note_rows=note_rows
        )
    except Exception as error:  # noqa: BLE001 - audit any renderer failure
        _record_export(
            session,
            company_id=company_id,
            month=month_start,
            filters=filters,
            actor=actor,
            month_public=month_public,
            snapshot=filtered.snapshot,
            success_run=filtered.success_run,
            employee_count=len(ordered),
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
        filters=filters,
        actor=actor,
        month_public=month_public,
        snapshot=filtered.snapshot,
        success_run=filtered.success_run,
        employee_count=len(ordered),
        status=PayrollExportStatus.SUCCEEDED,
    )
    return content


def export_headers(month: date) -> dict[str, str]:
    return {
        "Content-Disposition": content_disposition(
            payroll_detail_filename(month), payroll_detail_ascii_filename(month)
        ),
        "Cache-Control": "no-store",
    }


__all__ = [
    "MAX_EXPORT_ROWS",
    "ResultFilters",
    "export_headers",
    "export_payroll_detail",
    "get_result_detail",
    "list_results",
]
