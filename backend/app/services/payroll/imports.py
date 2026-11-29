"""Payroll monthly import preview, commit, discard, and batch history.

Preview parses CSV/TSV/XLSX or pasted delimited text with the shared parser,
maps the payroll-owned columns, validates rows against the employee scope, and
persists a 24-hour batch with row-level audit. Commit replaces each column
present in the file across the whole payroll scope, increments
``input_version`` once, and never calculates (spec 7 and ADR-0008).
"""

import hashlib
import uuid
from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal

from sqlalchemy import ColumnElement, delete, func
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, col, select

from app.core.errors import DomainError
from app.enums import (
    AttendanceMonthStatus,
    ImportSeverity,
    PayrollImportBatchSource,
    PayrollImportBatchStatus,
    PayrollImportRowStatus,
    PayrollInputSource,
    PayrollMonthStatus,
)
from app.models import (
    Employee,
    PayrollImportBatch,
    PayrollImportBatchRow,
    PayrollImportMappingTemplate,
    PayrollInputValue,
    PayrollMonth,
    PayrollMonthInput,
    SalaryFieldDef,
    User,
    get_datetime_utc,
)
from app.schemas_payroll.imports import (
    AttendanceStatus,
    ImportAttendanceCoveragePublic,
    ImportBatchRowPublic,
    ImportBatchRowsPublic,
    ImportCounts,
    ImportIgnoredColumnPublic,
    ImportImpactEmployeePublic,
    ImportImpactGroupPublic,
    ImportImpactPublic,
    ImportIssuePublic,
    ImportManualOverwriteGroupPublic,
    ImportManualOverwritePublic,
    ImportMonthAttendanceSamplePublic,
    ImportMonthContextPublic,
    ImportRowWarningPublic,
    ImportSamplePublic,
    PayrollImportBatchesPublic,
    PayrollImportBatchPublic,
    PayrollImportCommitPublic,
    PayrollImportMappingTemplatePublic,
    PayrollImportPreviewPublic,
)
from app.services.attendance.read_contract import (
    AttendanceMonthOverview,
    AttendanceSourceValues,
    read_attendance_month_overview,
)
from app.services.common import paginate
from app.services.companies import get_company_or_404
from app.services.importing import parsing as import_parsing
from app.services.importing.errors import ImportErrorCode
from app.services.payroll import import_columns, input_values, month_state
from app.services.payroll.common import amount_text, user_display_name
from app.services.payroll.errors import (
    IMPORT_WARNING_MESSAGES,
    ImportRowErrorCode,
    ImportWarningCode,
    PayrollErrorCode,
)

PARSER_VERSION = "payroll-import-v1"
PREVIEW_TTL = timedelta(hours=24)
MAX_PREVIEW_ISSUES = 100
MAX_SAMPLES = 20
MAX_IMPACT_ENTRIES = 100
CLEANUP_ROW_BUDGET = 5_000
SUPERSEDED_RAW_RETENTION = timedelta(days=90)
DISCARDED_METADATA_RETENTION = timedelta(days=90)
DISCARD_REASON_USER = "user"
DISCARD_REASON_EXPIRED = "expired"

BATCH_NOT_FOUND_MESSAGE = "导入批次不存在"
PREVIEW_EXPIRED_MESSAGE = "预览已过期，请重新上传或粘贴内容后再提交"
COMMIT_CONFLICT_MESSAGE = "批次已被其他操作更新，请刷新后重试"
NO_VALID_RECORDS_MESSAGE = "没有有效记录，无法提交"
SCOPE_CHANGED_MESSAGE = "员工范围已变化，请重新预览后再提交"
BATCH_NOT_PREVIEW_MESSAGE = "只有预览批次可以丢弃"
FILE_OR_TEXT_MESSAGE = "请上传文件或粘贴内容"
TEMPLATE_NOT_FOUND_MESSAGE = "未找到列映射模板"

__all__ = [
    "PARSER_VERSION",
    "commit_batch",
    "discard_batch",
    "get_batch",
    "list_batch_rows",
    "list_batches",
    "preview_import",
    "read_mapping_template",
]

DAY_FIELDS = (
    "weekday_full",
    "weekend_full",
    "weekday_attended",
    "weekend_attended",
    "paid_leave_days",
)
HOUR_AND_AMOUNT_FIELDS = (
    "ot_weekday_hours",
    "ot_weekend_hours",
    "ot_holiday_hours",
    "attendance_deduct",
)


def attendance_values_text(values: AttendanceSourceValues) -> dict[str, str]:
    """Serialize the nine attendance values with their contract scale."""
    rendered = {key: format(getattr(values, key), ".1f") for key in DAY_FIELDS}
    rendered.update(
        {key: format(getattr(values, key), ".2f") for key in HOUR_AND_AMOUNT_FIELDS}
    )
    return rendered


def _issue(
    *,
    code: str,
    message: str,
    severity: ImportSeverity,
    source_row_number: int | None = None,
    column_name: str | None = None,
    employee_no: str | None = None,
    field_key: str | None = None,
) -> ImportIssuePublic:
    return ImportIssuePublic(
        source_row_number=source_row_number,
        column_name=column_name,
        employee_no=employee_no,
        field_key=field_key,
        code=code,
        message=message,
        severity=severity,
    )


def _warning(
    code: ImportWarningCode,
    *,
    source_row_number: int | None = None,
    column_name: str | None = None,
    employee_no: str | None = None,
    field_key: str | None = None,
    message: str | None = None,
) -> ImportIssuePublic:
    return _issue(
        code=code,
        message=message or IMPORT_WARNING_MESSAGES[code],
        severity=ImportSeverity.WARNING,
        source_row_number=source_row_number,
        column_name=column_name,
        employee_no=employee_no,
        field_key=field_key,
    )


@dataclass
class RowOutcome:
    source_row_number: int
    employee_id: uuid.UUID | None
    employee_no_raw: str
    values: dict[str, str] = field(default_factory=dict)
    status: PayrollImportRowStatus = PayrollImportRowStatus.VALID
    error_code: str | None = None
    error_message: str | None = None
    warnings: list[ImportRowWarningPublic] = field(default_factory=list)
    raw_row: dict[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class ExistingValues:
    input_employee_ids: frozenset[uuid.UUID]
    values: dict[uuid.UUID, dict[str, PayrollInputValue]]


@dataclass
class ImpactOutcome:
    impact: ImportImpactPublic
    warnings: list[ImportIssuePublic]


def _row_warning(
    code: ImportWarningCode,
    *,
    field_key: str | None = None,
    message: str | None = None,
) -> ImportRowWarningPublic:
    return ImportRowWarningPublic(
        code=code,
        message=message or IMPORT_WARNING_MESSAGES[code],
        field_key=field_key,
    )


def _normalize_rows(
    table: import_columns.DetectedPayrollTable,
    *,
    registry: import_columns.ColumnRegistry,
    company_employees: Sequence[Employee],
    scoped_employees: Sequence[Employee],
) -> list[RowOutcome]:
    """Validate every data row against the file contract and employee scope."""
    by_no = {employee.employee_no: employee for employee in company_employees}
    scope_ids = {employee.id for employee in scoped_employees}
    employee_no_ref = table.employee_no_column
    name_ref = table.employee_name_column
    field_refs = {
        field_key: table.mapping[field_key] for field_key in table.importable_fields
    }

    raw_numbers = [_cell(row, employee_no_ref.index).strip() for row in table.data_rows]
    counts = Counter(number for number in raw_numbers if number)
    duplicated = {number for number, count in counts.items() if count > 1}

    outcomes: list[RowOutcome] = []
    for source_row, employee_no in zip(table.data_rows, raw_numbers, strict=True):
        raw_row = {
            column: _cell(source_row, index)
            for index, column in enumerate(table.header_columns)
        }
        outcome = RowOutcome(
            source_row_number=source_row.row_number,
            employee_id=None,
            employee_no_raw=employee_no,
            raw_row=raw_row,
        )
        outcomes.append(outcome)

        if not employee_no:
            _row_error(
                outcome,
                ImportRowErrorCode.MISSING_REQUIRED,
                "该行缺少工号",
            )
            continue
        if employee_no in duplicated:
            _row_error(
                outcome,
                ImportRowErrorCode.DUPLICATE_EMPLOYEE_NO,
                f"工号 {employee_no} 在本文件中重复出现",
            )
            continue
        employee = by_no.get(employee_no)
        if employee is None:
            _row_error(
                outcome,
                ImportRowErrorCode.UNKNOWN_EMPLOYEE,
                f"工号 {employee_no} 不存在",
            )
            continue
        outcome.employee_id = employee.id
        if employee.id not in scope_ids:
            _row_error(
                outcome,
                ImportRowErrorCode.OUT_OF_EMPLOYMENT,
                f"{employee.name}（{employee_no}）不在本月在册范围",
            )
            continue

        if name_ref is not None:
            file_name = _cell(source_row, name_ref.index).strip()
            if file_name and file_name != employee.name:
                outcome.warnings.append(
                    _row_warning(
                        ImportWarningCode.NAME_MISMATCH,
                        field_key=import_columns.EMPLOYEE_NAME,
                        message=(
                            f"工号匹配但姓名不一致：源={file_name}，"
                            f"系统={employee.name}；以工号为准"
                        ),
                    )
                )

        for field_key, ref in field_refs.items():
            spec = registry.specs[field_key]
            raw_value = _cell(source_row, ref.index)
            try:
                parsed = import_columns.parse_amount(raw_value, category=spec.category)
            except import_columns.ImportValueError as error:
                _row_error(
                    outcome,
                    error.code,
                    f"「{spec.label}」{error.message}",
                )
                break
            outcome.values[field_key] = amount_text(parsed.value)
            for warning_code in parsed.warnings:
                outcome.warnings.append(
                    _row_warning(
                        warning_code,
                        field_key=field_key,
                        message=f"「{spec.label}」正数扣款已转为负数",
                    )
                )

    return outcomes


def _cell(row: import_parsing.SourceRow, index: int) -> str:
    return row.cells[index] if index < len(row.cells) else ""


def _row_error(
    outcome: RowOutcome,
    code: ImportRowErrorCode,
    message: str,
) -> None:
    outcome.status = PayrollImportRowStatus.ERROR
    outcome.error_code = code.value
    outcome.error_message = message[:500]


def _load_existing_values(
    session: Session, month_row: PayrollMonth | None
) -> ExistingValues:
    if month_row is None:
        return ExistingValues(frozenset(), {})
    input_rows = list(
        session.exec(
            select(PayrollMonthInput).where(
                col(PayrollMonthInput.payroll_month_id) == month_row.id
            )
        ).all()
    )
    if not input_rows:
        return ExistingValues(frozenset(), {})
    values: dict[uuid.UUID, dict[str, PayrollInputValue]] = defaultdict(dict)
    rows = session.exec(
        select(PayrollMonthInput, PayrollInputValue, SalaryFieldDef)
        .join(
            PayrollInputValue,
            col(PayrollInputValue.input_id) == col(PayrollMonthInput.id),
        )
        .join(
            SalaryFieldDef,
            col(PayrollInputValue.field_def_id) == col(SalaryFieldDef.id),
        )
        .where(col(PayrollMonthInput.payroll_month_id) == month_row.id)
    ).all()
    for input_row, value_row, field_def in rows:
        values[input_row.employee_id][field_def.field_key] = value_row
    return ExistingValues(
        input_employee_ids=frozenset(input_row.employee_id for input_row in input_rows),
        values=dict(values),
    )


def _employee_public(employee: Employee) -> ImportImpactEmployeePublic:
    return ImportImpactEmployeePublic(
        employee_id=employee.id,
        employee_no=employee.employee_no,
        employee_name=employee.name,
    )


def _group(employees: Iterable[Employee]) -> ImportImpactGroupPublic:
    items = list(employees)
    return ImportImpactGroupPublic(
        count=len(items),
        employees=[_employee_public(item) for item in items[:MAX_IMPACT_ENTRIES]],
    )


def _build_impact(
    *,
    outcomes: Sequence[RowOutcome],
    scoped: Sequence[Employee],
    present_fields: Sequence[str],
    field_labels: dict[str, str],
    existing: ExistingValues,
) -> ImpactOutcome:
    scoped_by_id = {employee.id: employee for employee in scoped}
    valid_rows = [
        outcome
        for outcome in outcomes
        if outcome.status is PayrollImportRowStatus.VALID
        and outcome.employee_id is not None
    ]
    valid_ids = {outcome.employee_id for outcome in valid_rows}
    missing = [employee for employee in scoped if employee.id not in valid_ids]

    added: list[Employee] = []
    changed: list[Employee] = []
    zeroed: list[Employee] = []
    overwrites: list[ImportManualOverwritePublic] = []
    warnings: list[ImportIssuePublic] = []

    for outcome in valid_rows:
        employee_id = outcome.employee_id
        assert employee_id is not None
        employee = scoped_by_id[employee_id]
        current = existing.values.get(employee_id, {})
        if employee_id not in existing.input_employee_ids:
            added.append(employee)
        changed_here = False
        for field_key in present_fields:
            old_row = current.get(field_key)
            old = old_row.value if old_row is not None else Decimal("0")
            new = Decimal(outcome.values.get(field_key, "0"))
            if old == new:
                continue
            changed_here = True
            if old_row is not None and old_row.source is PayrollInputSource.MANUAL:
                item = _manual_overwrite(
                    employee,
                    field_key=field_key,
                    field_labels=field_labels,
                    old=old,
                    new=new,
                )
                overwrites.append(item)
                warnings.append(
                    _warning(
                        ImportWarningCode.MANUAL_OVERWRITE,
                        employee_no=employee.employee_no,
                        field_key=field_key,
                        message=(
                            f"将覆盖 {employee.name} 的手工值（"
                            f"{field_labels[field_key]}）："
                            f"{amount_text(old)} → {amount_text(new)}"
                        ),
                    )
                )
        if changed_here:
            changed.append(employee)

    for employee in missing:
        current = existing.values.get(employee.id, {})
        has_nonzero = any(
            current.get(field_key) is not None and current[field_key].value != 0
            for field_key in present_fields
        )
        if has_nonzero:
            zeroed.append(employee)
        warnings.append(
            _warning(
                ImportWarningCode.MISSING_EMPLOYEE,
                employee_no=employee.employee_no,
                message=(
                    f"{employee.name}（{employee.employee_no}）不在文件中，"
                    f"出现的 {len(present_fields)} 个薪资列将按 0 写入"
                ),
            )
        )
        for field_key in present_fields:
            old_row = current.get(field_key)
            if old_row is None or old_row.source is not PayrollInputSource.MANUAL:
                continue
            if old_row.value == 0:
                continue
            overwrites.append(
                _manual_overwrite(
                    employee,
                    field_key=field_key,
                    field_labels=field_labels,
                    old=old_row.value,
                    new=Decimal("0"),
                )
            )
            warnings.append(
                _warning(
                    ImportWarningCode.MANUAL_OVERWRITE,
                    employee_no=employee.employee_no,
                    field_key=field_key,
                    message=(
                        f"将覆盖 {employee.name} 的手工值（"
                        f"{field_labels[field_key]}）："
                        f"{amount_text(old_row.value)} → 0.00"
                    ),
                )
            )

    return ImpactOutcome(
        impact=ImportImpactPublic(
            added=_group(added),
            changed=_group(changed),
            zeroed=_group(zeroed),
            missing=_group(missing),
            manual_overwrites=ImportManualOverwriteGroupPublic(
                count=len(overwrites),
                values=overwrites[:MAX_IMPACT_ENTRIES],
            ),
        ),
        warnings=warnings,
    )


def _manual_overwrite(
    employee: Employee,
    *,
    field_key: str,
    field_labels: dict[str, str],
    old: Decimal,
    new: Decimal,
) -> ImportManualOverwritePublic:
    return ImportManualOverwritePublic(
        employee_id=employee.id,
        employee_no=employee.employee_no,
        employee_name=employee.name,
        field_key=field_key,
        field_label=field_labels[field_key],
        old_value=amount_text(old),
        new_value=amount_text(new),
    )


def _coverage(
    session: Session,
    *,
    overview: AttendanceMonthOverview,
    scoped: Sequence[Employee],
) -> ImportAttendanceCoveragePublic:
    status: AttendanceStatus
    if overview.attendance_month_id is None:
        status = "missing"
    elif overview.status is AttendanceMonthStatus.LOCKED:
        status = "locked"
    else:
        status = "unlocked"

    missing: list[Employee] = []
    extra: list[Employee] = []
    inconsistent: list[Employee] = []
    if status == "locked":
        scoped_ids = {employee.id for employee in scoped}
        summary_ids = set(overview.summaries)
        scoped_by_id = {employee.id: employee for employee in scoped}
        missing = [employee for employee in scoped if employee.id not in summary_ids]
        extra_ids = summary_ids - scoped_ids
        inconsistent_ids = set(overview.inconsistent_employee_ids) & summary_ids
        extra = _employees_by_ids(session, extra_ids, fallback=scoped_by_id)
        inconsistent = _employees_by_ids(
            session, inconsistent_ids, fallback=scoped_by_id
        )

    return ImportAttendanceCoveragePublic(
        status=status,
        attendance_month_id=overview.attendance_month_id,
        snapshot_version=overview.snapshot_version,
        locked_at=overview.locked_at,
        summary_count=len(overview.summaries),
        missing=_group(missing),
        extra=_group(extra),
        inconsistent=_group(inconsistent),
    )


def _employees_by_ids(
    session: Session,
    employee_ids: Iterable[uuid.UUID],
    *,
    fallback: dict[uuid.UUID, Employee],
) -> list[Employee]:
    ids = list(employee_ids)
    if not ids:
        return []
    rows = {
        employee.id: employee
        for employee in session.exec(
            select(Employee).where(col(Employee.id).in_(ids))
        ).all()
    }
    employees = [
        rows.get(employee_id) or fallback[employee_id]
        for employee_id in ids
        if employee_id in rows or employee_id in fallback
    ]
    return sorted(employees, key=lambda employee: employee.employee_no)


def _column_warnings(
    ignored: Sequence[import_columns.IgnoredColumn],
) -> list[ImportIssuePublic]:
    return [
        _warning(
            item.warning_code,
            column_name=item.column,
            field_key=item.field_key,
            message=f"「{item.column}」{IMPORT_WARNING_MESSAGES[item.warning_code]}",
        )
        for item in ignored
    ]


def preview_import(
    session: Session,
    *,
    company_id: uuid.UUID,
    month: date,
    operator: User,
    content: bytes | None = None,
    text: str | None = None,
    file_name: str | None = None,
    sheet_name: str | None = None,
    column_mapping: dict[str, str | int | None] | None = None,
) -> PayrollImportPreviewPublic:
    """Parse an upload or paste and persist a committable preview batch."""
    get_company_or_404(session, company_id)
    _cleanup_staging(session, get_datetime_utc())
    session.commit()
    if (content is None) == (text is None):
        raise DomainError(ImportErrorCode.IMPORT_PARSE_FAILED, FILE_OR_TEXT_MESSAGE)

    if content is not None:
        source = PayrollImportBatchSource.UPLOAD
        parsed = import_parsing.parse_upload(
            content=content, file_name=file_name or "", sheet_name=sheet_name
        )
        file_size = len(content)
        file_sha256 = hashlib.sha256(content).hexdigest()
        resolved_name = file_name
    else:
        assert text is not None
        source = PayrollImportBatchSource.PASTE
        parsed = import_parsing.parse_paste(text=text)
        payload = text.encode("utf-8")
        file_size = len(payload)
        file_sha256 = hashlib.sha256(payload).hexdigest()
        resolved_name = None

    registry = import_columns.build_registry(session)
    table = import_columns.detect_table(parsed.rows, registry, overrides=column_mapping)
    employees = import_columns.company_employees(session, company_id=company_id)
    scoped = [employee for employee in employees if _in_scope(employee, month)]
    outcomes = _normalize_rows(
        table,
        registry=registry,
        company_employees=employees,
        scoped_employees=scoped,
    )

    month_row = month_state.existing_month(session, company_id, month)
    existing = _load_existing_values(session, month_row)
    field_labels = {
        field_key: registry.specs[field_key].label
        for field_key in table.importable_fields
    }
    impact_outcome = _build_impact(
        outcomes=outcomes,
        scoped=scoped,
        present_fields=table.importable_fields,
        field_labels=field_labels,
        existing=existing,
    )
    overview = read_attendance_month_overview(
        session, company_id=company_id, month=month
    )
    coverage = _coverage(session, overview=overview, scoped=scoped)

    source_rows = len(table.data_rows)
    valid_records = sum(
        1 for outcome in outcomes if outcome.status is PayrollImportRowStatus.VALID
    )
    error_records = sum(
        1 for outcome in outcomes if outcome.status is PayrollImportRowStatus.ERROR
    )
    warning_records = sum(1 for outcome in outcomes if outcome.warnings)
    warning_counts: Counter[str] = Counter(
        warning.code for outcome in outcomes for warning in outcome.warnings
    )
    warning_counts.update(warning.code for warning in impact_outcome.warnings)
    warning_counts.update(item.warning_code.value for item in table.ignored_columns)

    errors = [
        _issue(
            code=outcome.error_code or "",
            message=outcome.error_message or "",
            severity=ImportSeverity.ERROR,
            source_row_number=outcome.source_row_number,
            employee_no=outcome.employee_no_raw or None,
        )
        for outcome in outcomes
        if outcome.status is PayrollImportRowStatus.ERROR
    ]
    row_warnings = [
        _issue(
            code=warning.code,
            message=warning.message,
            severity=ImportSeverity.WARNING,
            source_row_number=outcome.source_row_number,
            employee_no=outcome.employee_no_raw or None,
            field_key=warning.field_key,
        )
        for outcome in outcomes
        for warning in outcome.warnings
    ]
    warnings = [
        *_column_warnings(table.ignored_columns),
        *row_warnings,
        *impact_outcome.warnings,
    ]

    now = get_datetime_utc()
    batch = PayrollImportBatch(
        company_id=company_id,
        month=month.replace(day=1),
        status=PayrollImportBatchStatus.PREVIEW,
        source=source,
        file_name=resolved_name,
        file_size=file_size,
        file_sha256=file_sha256,
        sheet_name=parsed.sheet_name,
        header_row_number=table.header_row_number,
        header_columns=table.header_columns,
        column_mapping=table.mapping_snapshot,
        parser_version=PARSER_VERSION,
        source_rows=source_rows,
        valid_records=valid_records,
        error_records=error_records,
        warning_records=warning_records,
        warning_counts=dict(warning_counts),
        operator_id=operator.id,
        operator_name=user_display_name(operator),
        created_at=now,
        expires_at=now + PREVIEW_TTL,
    )
    session.add(batch)
    session.flush()
    _persist_rows(session, batch.id, outcomes)
    session.commit()
    session.refresh(batch)

    can_commit, blocked_reason = _commit_gate(
        session, batch, now=now, month_row=month_row
    )
    batch_public = _batch_public(
        batch,
        registry=registry,
        can_commit=can_commit,
        blocked_reason=blocked_reason,
    )
    batch_public.impact = impact_outcome.impact
    return PayrollImportPreviewPublic(
        batch=batch_public,
        stats=ImportCounts(
            source_rows=source_rows,
            valid_records=valid_records,
            error_records=error_records,
            warning_records=warning_records,
            warning_counts=dict(warning_counts),
        ),
        errors=errors[:MAX_PREVIEW_ISSUES],
        warnings=warnings[:MAX_PREVIEW_ISSUES],
        error_total=len(errors),
        warning_total=len(warnings),
        samples=_samples(
            session, outcomes[:MAX_SAMPLES], employees=None, overview=overview
        ),
        impact=impact_outcome.impact,
        attendance_coverage=coverage,
        ignored_columns=_ignored_public(table.ignored_columns),
        can_commit=can_commit,
        commit_blocked_reason=blocked_reason,
    )


def _in_scope(employee: Employee, month: date) -> bool:
    return import_columns.employee_in_scope(employee, month)


def _persist_rows(
    session: Session, batch_id: uuid.UUID, outcomes: Sequence[RowOutcome]
) -> None:
    for outcome in outcomes:
        session.add(
            PayrollImportBatchRow(
                batch_id=batch_id,
                source_row_number=outcome.source_row_number,
                employee_id=outcome.employee_id,
                employee_no_raw=outcome.employee_no_raw or None,
                values=outcome.values,
                status=outcome.status,
                error_code=outcome.error_code,
                error_message=outcome.error_message,
                warnings=[warning.model_dump() for warning in outcome.warnings],
                raw_row=outcome.raw_row,
            )
        )
    session.flush()


def _samples(
    session: Session,
    outcomes: Sequence[RowOutcome],
    *,
    employees: dict[uuid.UUID, Employee] | None = None,
    overview: AttendanceMonthOverview | None = None,
) -> list[ImportSamplePublic]:
    if employees is None:
        ids = {
            outcome.employee_id
            for outcome in outcomes
            if outcome.employee_id is not None
        }
        employees = {
            employee.id: employee
            for employee in session.exec(
                select(Employee).where(col(Employee.id).in_(ids))
            ).all()
        }
    samples: list[ImportSamplePublic] = []
    locked_summaries: Mapping[uuid.UUID, AttendanceSourceValues] = (
        overview.summaries
        if overview is not None and overview.status is AttendanceMonthStatus.LOCKED
        else {}
    )
    for outcome in outcomes:
        employee = employees.get(outcome.employee_id) if outcome.employee_id else None
        attendance_values = (
            attendance_values_text(locked_summaries[outcome.employee_id])
            if outcome.employee_id is not None
            and outcome.employee_id in locked_summaries
            else None
        )
        samples.append(
            ImportSamplePublic(
                source_row_number=outcome.source_row_number,
                employee_id=outcome.employee_id,
                employee_no=(
                    employee.employee_no
                    if employee
                    else outcome.employee_no_raw or None
                ),
                employee_name=employee.name if employee else None,
                values=outcome.values,
                attendance_values=attendance_values,
                status=outcome.status,
                error_code=outcome.error_code,
                error_message=outcome.error_message,
                warnings=outcome.warnings,
            )
        )
    return samples


def _ignored_public(
    ignored: Sequence[import_columns.IgnoredColumn],
) -> list[ImportIgnoredColumnPublic]:
    return [
        ImportIgnoredColumnPublic(
            column=item.column,
            kind=item.kind,
            field_key=item.field_key,
            warning_code=item.warning_code.value,
        )
        for item in ignored
    ]


def _batch_public(
    batch: PayrollImportBatch,
    *,
    registry: import_columns.ColumnRegistry,
    can_commit: bool,
    blocked_reason: str | None,
    samples: list[ImportSamplePublic] | None = None,
) -> PayrollImportBatchPublic:
    return PayrollImportBatchPublic(
        id=batch.id,
        company_id=batch.company_id,
        month=batch.month.strftime("%Y-%m"),
        status=batch.status,
        source=batch.source,
        file_name=batch.file_name,
        file_size=batch.file_size,
        file_sha256=batch.file_sha256,
        sheet_name=batch.sheet_name,
        header_row_number=batch.header_row_number,
        header_columns=batch.header_columns or [],
        column_mapping=batch.column_mapping or {},
        parser_version=batch.parser_version,
        source_rows=batch.source_rows,
        valid_records=batch.valid_records,
        error_records=batch.error_records,
        warning_records=batch.warning_records,
        warning_counts=batch.warning_counts or {},
        operator_id=batch.operator_id,
        operator_name=batch.operator_name,
        created_at=batch.created_at,
        committed_at=batch.committed_at,
        superseded_at=batch.superseded_at,
        discarded_at=batch.discarded_at,
        expires_at=batch.expires_at,
        superseded_by_batch_id=batch.superseded_by_batch_id,
        discard_reason=batch.discard_reason,
        payroll_month_id=batch.payroll_month_id,
        counts=ImportCounts(
            source_rows=batch.source_rows,
            valid_records=batch.valid_records,
            error_records=batch.error_records,
            warning_records=batch.warning_records,
            warning_counts=batch.warning_counts or {},
        ),
        can_commit=can_commit,
        commit_blocked_reason=blocked_reason,
        ignored_columns=_ignored_public(
            import_columns.ignored_columns_for(
                batch.header_columns or [],
                batch.column_mapping or {},
                registry,
            )
        ),
        samples=samples,
    )


def _commit_gate(
    session: Session,
    batch: PayrollImportBatch,
    *,
    now: datetime,
    month_row: PayrollMonth | None = None,
) -> tuple[bool, str | None]:
    if batch.status is not PayrollImportBatchStatus.PREVIEW:
        if (
            batch.status is PayrollImportBatchStatus.DISCARDED
            and batch.discard_reason == DISCARD_REASON_EXPIRED
        ):
            return False, PayrollErrorCode.PREVIEW_EXPIRED.value
        return False, None
    if batch.expires_at is not None and batch.expires_at <= now:
        return False, PayrollErrorCode.PREVIEW_EXPIRED.value
    if batch.valid_records == 0:
        return False, PayrollErrorCode.NO_VALID_RECORDS.value
    month_row = month_row or month_state.existing_month(
        session, batch.company_id, batch.month
    )
    if month_row is not None:
        blocked = month_state.editability_block(month_row)
        if blocked is not None:
            return False, blocked.value
    return True, None


def commit_batch(
    session: Session,
    batch_id: uuid.UUID,
    *,
    operator: User,
) -> PayrollImportCommitPublic:
    """Write every column present in the file across the payroll scope."""
    now = get_datetime_utc()
    _cleanup_staging(session, now)
    session.commit()
    batch = _get_batch_or_404(session, batch_id)

    if batch.status is PayrollImportBatchStatus.COMMITTED:
        return _commit_result(session, batch)
    if (
        batch.status is PayrollImportBatchStatus.DISCARDED
        and batch.discard_reason == DISCARD_REASON_EXPIRED
    ):
        raise DomainError(PayrollErrorCode.PREVIEW_EXPIRED, PREVIEW_EXPIRED_MESSAGE)
    if batch.status is not PayrollImportBatchStatus.PREVIEW:
        raise DomainError(
            PayrollErrorCode.IMPORT_COMMIT_CONFLICT, COMMIT_CONFLICT_MESSAGE
        )
    if batch.expires_at is not None and batch.expires_at <= now:
        raise DomainError(PayrollErrorCode.PREVIEW_EXPIRED, PREVIEW_EXPIRED_MESSAGE)
    if batch.valid_records == 0:
        raise DomainError(PayrollErrorCode.NO_VALID_RECORDS, NO_VALID_RECORDS_MESSAGE)

    prior_committed = _current_committed(session, batch)
    prior_committed_id = prior_committed.id if prior_committed is not None else None

    superseded_id: uuid.UUID | None = None
    try:
        with month_state.calculation_lock(
            session,
            batch.company_id,
            batch.month,
            busy_code=PayrollErrorCode.IMPORT_COMMIT_CONFLICT,
        ):
            month_row = month_state.get_or_create_month(
                session, batch.company_id, batch.month
            )
            month_state.ensure_month_editable(month_row)

            target = _get_batch_for_update(session, batch.id)
            if target.status is PayrollImportBatchStatus.COMMITTED:
                return _commit_result(session, target)
            if target.status is not PayrollImportBatchStatus.PREVIEW:
                raise DomainError(
                    PayrollErrorCode.IMPORT_COMMIT_CONFLICT, COMMIT_CONFLICT_MESSAGE
                )

            current = _current_committed(session, target)
            current_id = current.id if current is not None else None
            if current_id != prior_committed_id:
                raise DomainError(
                    PayrollErrorCode.IMPORT_COMMIT_CONFLICT, COMMIT_CONFLICT_MESSAGE
                )

            rows = _valid_rows_with_employees(session, target.id)
            registry = import_columns.build_registry(session)
            scoped = import_columns.scoped_employees(
                session, company_id=target.company_id, month=target.month
            )
            _revalidate_scope(rows, scoped)
            present_fields = _present_fields(target, registry)
            if not present_fields:
                raise DomainError(
                    PayrollErrorCode.NO_VALID_RECORDS, NO_VALID_RECORDS_MESSAGE
                )

            if current is not None:
                superseded_id = current.id
                current.status = PayrollImportBatchStatus.SUPERSEDED
                current.superseded_at = now
                current.superseded_by_batch_id = target.id
                session.add(current)
                session.flush()

            _write_inputs(
                session,
                month_row=month_row,
                scoped=scoped,
                rows=rows,
                present_fields=present_fields,
                batch=target,
                operator=operator,
                now=now,
            )
            month_row.input_version += 1
            month_row.updated_at = now
            session.add(month_row)

            target.status = PayrollImportBatchStatus.COMMITTED
            target.committed_at = now
            target.expires_at = None
            target.payroll_month_id = month_row.id
            session.add(target)
            _save_mapping_template(session, target)
            session.commit()
    except IntegrityError:
        session.rollback()
        raise DomainError(
            PayrollErrorCode.IMPORT_COMMIT_CONFLICT, COMMIT_CONFLICT_MESSAGE
        )
    except DomainError:
        session.rollback()
        raise
    session.refresh(target)
    return _commit_result(session, target, superseded_batch_id=superseded_id)


def _revalidate_scope(
    rows: Sequence[tuple[PayrollImportBatchRow, Employee | None]],
    scoped: Sequence[Employee],
) -> None:
    scope_ids = {employee.id for employee in scoped}
    invalid = any(
        row.employee_id is None or employee is None or row.employee_id not in scope_ids
        for row, employee in rows
    )
    if invalid:
        raise DomainError(PayrollErrorCode.SCOPE_CHANGED, SCOPE_CHANGED_MESSAGE)


def _present_fields(
    batch: PayrollImportBatch, registry: import_columns.ColumnRegistry
) -> tuple[str, ...]:
    return tuple(
        field_key
        for field_key in (batch.column_mapping or {})
        if registry.kind(field_key) == "importable"
    )


def _write_inputs(
    session: Session,
    *,
    month_row: PayrollMonth,
    scoped: Sequence[Employee],
    rows: Sequence[tuple[PayrollImportBatchRow, Employee | None]],
    present_fields: Sequence[str],
    batch: PayrollImportBatch,
    operator: User,
    now: datetime,
) -> None:
    field_defs = {
        field.field_key: field
        for field in session.exec(
            select(SalaryFieldDef).where(
                col(SalaryFieldDef.field_key).in_(present_fields)
            )
        ).all()
    }
    missing_fields = [field for field in present_fields if field not in field_defs]
    if missing_fields:
        raise DomainError(
            PayrollErrorCode.SCOPE_CHANGED,
            SCOPE_CHANGED_MESSAGE,
            field_errors=dict.fromkeys(missing_fields, "字段定义已变化"),
        )

    values_by_employee: dict[uuid.UUID, dict[str, str]] = {}
    for row, _employee in rows:
        if row.employee_id is not None and row.status is PayrollImportRowStatus.VALID:
            values_by_employee[row.employee_id] = dict(row.values or {})

    inputs = {
        input_row.employee_id: input_row
        for input_row in session.exec(
            select(PayrollMonthInput).where(
                col(PayrollMonthInput.payroll_month_id) == month_row.id
            )
        ).all()
    }
    existing_values: dict[tuple[uuid.UUID, str], PayrollInputValue] = {}
    if inputs:
        by_employee = input_values.values_by_employee(session, month_row.id)
        existing_values = {
            (inputs[employee_id].id, field_key): value_row
            for employee_id, values in by_employee.items()
            for field_key, value_row in values.items()
        }

    for employee in scoped:
        input_row = inputs.get(employee.id)
        if input_row is None:
            input_row = PayrollMonthInput(
                payroll_month_id=month_row.id,
                employee_id=employee.id,
                created_at=now,
                updated_at=now,
            )
            session.add(input_row)
            session.flush()
            inputs[employee.id] = input_row
        file_values = values_by_employee.get(employee.id, {})
        for field_key in present_fields:
            field = field_defs[field_key]
            value = Decimal(file_values.get(field_key, "0"))
            target = existing_values.get((input_row.id, field_key))
            if target is None:
                target = PayrollInputValue(
                    input_id=input_row.id,
                    field_def_id=field.id,
                    value=value,
                    source=PayrollInputSource.IMPORT,
                    source_batch_id=batch.id,
                    updated_by=operator.id,
                    updated_by_name=user_display_name(operator),
                    updated_at=now,
                )
                session.add(target)
                existing_values[(input_row.id, field_key)] = target
            else:
                target.value = value
                target.source = PayrollInputSource.IMPORT
                target.source_batch_id = batch.id
                target.updated_by = operator.id
                target.updated_by_name = user_display_name(operator)
                target.updated_at = now
                session.add(target)
    session.flush()


def _valid_rows_with_employees(
    session: Session, batch_id: uuid.UUID
) -> list[tuple[PayrollImportBatchRow, Employee | None]]:
    rows = list(
        session.exec(
            select(PayrollImportBatchRow)
            .where(
                col(PayrollImportBatchRow.batch_id) == batch_id,
                col(PayrollImportBatchRow.status) == PayrollImportRowStatus.VALID,
            )
            .order_by(col(PayrollImportBatchRow.source_row_number))
        ).all()
    )
    employee_ids = {row.employee_id for row in rows if row.employee_id is not None}
    employees = {
        employee.id: employee
        for employee in session.exec(
            select(Employee).where(col(Employee.id).in_(employee_ids))
        ).all()
    }
    return [
        (
            row,
            employees.get(row.employee_id) if row.employee_id is not None else None,
        )
        for row in rows
    ]


def _save_mapping_template(session: Session, batch: PayrollImportBatch) -> None:
    template = session.exec(
        select(PayrollImportMappingTemplate).where(
            col(PayrollImportMappingTemplate.company_id) == batch.company_id
        )
    ).first()
    now = get_datetime_utc()
    if template is None:
        template = PayrollImportMappingTemplate(
            company_id=batch.company_id,
            column_mapping=batch.column_mapping or {},
            created_at=now,
            updated_at=now,
        )
        try:
            with session.begin_nested():
                session.add(template)
                session.flush()
        except IntegrityError:
            template = session.exec(
                select(PayrollImportMappingTemplate).where(
                    col(PayrollImportMappingTemplate.company_id) == batch.company_id
                )
            ).one()
            template.column_mapping = batch.column_mapping or {}
            template.updated_at = now
            session.add(template)
        return
    template.column_mapping = batch.column_mapping or {}
    template.updated_at = now
    session.add(template)


def _commit_result(
    session: Session,
    batch: PayrollImportBatch,
    *,
    superseded_batch_id: uuid.UUID | None = None,
) -> PayrollImportCommitPublic:
    month_row = (
        session.get(PayrollMonth, batch.payroll_month_id)
        if batch.payroll_month_id is not None
        else month_state.existing_month(session, batch.company_id, batch.month)
    )
    registry = import_columns.build_registry(session)
    can_commit, blocked_reason = _commit_gate(
        session, batch, now=get_datetime_utc(), month_row=month_row
    )
    return PayrollImportCommitPublic(
        batch=_batch_public(
            batch,
            registry=registry,
            can_commit=can_commit,
            blocked_reason=blocked_reason,
        ),
        superseded_batch_id=superseded_batch_id,
        month=batch.month.strftime("%Y-%m"),
        input_version=month_row.input_version if month_row is not None else 0,
        needs_recalc=True,
    )


def discard_batch(session: Session, batch_id: uuid.UUID) -> PayrollImportBatchPublic:
    """Discard a preview, deleting its rows immediately and keeping metadata."""
    batch = _get_batch_for_update(session, batch_id)
    if batch.status is not PayrollImportBatchStatus.PREVIEW:
        raise DomainError(
            PayrollErrorCode.IMPORT_COMMIT_CONFLICT, BATCH_NOT_PREVIEW_MESSAGE
        )
    _delete_batch_rows(session, batch.id)
    now = get_datetime_utc()
    batch.status = PayrollImportBatchStatus.DISCARDED
    batch.discarded_at = now
    batch.discard_reason = DISCARD_REASON_USER
    batch.expires_at = None
    session.add(batch)
    session.commit()
    session.refresh(batch)
    registry = import_columns.build_registry(session)
    can_commit, blocked_reason = _commit_gate(session, batch, now=now, month_row=None)
    return _batch_public(
        batch,
        registry=registry,
        can_commit=can_commit,
        blocked_reason=blocked_reason,
    )


def get_batch(session: Session, batch_id: uuid.UUID) -> PayrollImportBatchPublic:
    """Return one batch with counts, mapping, samples, and preview impact."""
    batch = _get_batch_or_404(session, batch_id)
    registry = import_columns.build_registry(session)
    now = get_datetime_utc()
    month_row = month_state.existing_month(session, batch.company_id, batch.month)
    can_commit, blocked_reason = _commit_gate(
        session, batch, now=now, month_row=month_row
    )
    rows = list(
        session.exec(
            select(PayrollImportBatchRow)
            .where(col(PayrollImportBatchRow.batch_id) == batch.id)
            .order_by(col(PayrollImportBatchRow.source_row_number))
        ).all()
    )
    outcomes = _outcomes_from_rows(rows)
    overview = read_attendance_month_overview(
        session, company_id=batch.company_id, month=batch.month
    )
    samples = _samples(session, outcomes[:MAX_SAMPLES], overview=overview)
    public = _batch_public(
        batch,
        registry=registry,
        can_commit=can_commit,
        blocked_reason=blocked_reason,
        samples=samples,
    )
    if batch.status is PayrollImportBatchStatus.PREVIEW:
        scoped = import_columns.scoped_employees(
            session, company_id=batch.company_id, month=batch.month
        )
        present_fields = _present_fields(batch, registry)
        existing = _load_existing_values(session, month_row)
        impact = _build_impact(
            outcomes=outcomes,
            scoped=scoped,
            present_fields=present_fields,
            field_labels={
                field_key: registry.specs[field_key].label
                for field_key in present_fields
            },
            existing=existing,
        )
        public.impact = impact.impact
    return public


def _outcomes_from_rows(
    rows: Sequence[PayrollImportBatchRow],
) -> list[RowOutcome]:
    return [
        RowOutcome(
            source_row_number=row.source_row_number,
            employee_id=row.employee_id,
            employee_no_raw=row.employee_no_raw or "",
            values=dict(row.values or {}),
            status=row.status,
            error_code=row.error_code,
            error_message=row.error_message,
            warnings=[
                ImportRowWarningPublic.model_validate(warning)
                for warning in (row.warnings or [])
            ],
            raw_row=dict(row.raw_row or {}),
        )
        for row in rows
    ]


def list_batch_rows(
    session: Session,
    batch_id: uuid.UUID,
    *,
    status: PayrollImportRowStatus | None,
    severity: ImportSeverity | None,
    skip: int,
    limit: int,
) -> ImportBatchRowsPublic:
    """Page the batch's rows with optional status and severity filters."""
    _get_batch_or_404(session, batch_id)
    filters: list[ColumnElement[bool]] = [
        col(PayrollImportBatchRow.batch_id) == batch_id
    ]
    if status is not None:
        filters.append(col(PayrollImportBatchRow.status) == status)
    if severity is ImportSeverity.ERROR:
        filters.append(
            col(PayrollImportBatchRow.status) == PayrollImportRowStatus.ERROR
        )
    elif severity is ImportSeverity.WARNING:
        filters.append(
            col(PayrollImportBatchRow.status) != PayrollImportRowStatus.ERROR
        )
        filters.append(func.jsonb_array_length(PayrollImportBatchRow.warnings) > 0)
    statement = (
        select(PayrollImportBatchRow)
        .where(*filters)
        .order_by(col(PayrollImportBatchRow.source_row_number).asc())
    )
    count_statement = (
        select(func.count()).select_from(PayrollImportBatchRow).where(*filters)
    )
    rows, count = paginate(session, statement, count_statement, skip=skip, limit=limit)
    employee_ids = {row.employee_id for row in rows if row.employee_id is not None}
    employees = {
        employee.id: employee
        for employee in session.exec(
            select(Employee).where(col(Employee.id).in_(employee_ids))
        ).all()
    }
    data: list[ImportBatchRowPublic] = []
    for row in rows:
        employee = employees.get(row.employee_id) if row.employee_id else None
        data.append(
            ImportBatchRowPublic(
                id=row.id,
                source_row_number=row.source_row_number,
                employee_id=row.employee_id,
                employee_no_raw=row.employee_no_raw,
                employee_no=(employee.employee_no if employee else row.employee_no_raw),
                employee_name=employee.name if employee else None,
                values=dict(row.values or {}),
                status=row.status,
                error_code=row.error_code,
                error_message=row.error_message,
                warnings=[
                    ImportRowWarningPublic.model_validate(warning)
                    for warning in (row.warnings or [])
                ],
                raw_row=dict(row.raw_row or {}),
            )
        )
    return ImportBatchRowsPublic(data=data, count=count)


def list_batches(
    session: Session,
    *,
    company_id: uuid.UUID,
    month: date | None,
    status: PayrollImportBatchStatus | None,
    skip: int,
    limit: int,
) -> PayrollImportBatchesPublic:
    """Batch history for one company, newest first, with month context."""
    get_company_or_404(session, company_id)
    _cleanup_staging(session, get_datetime_utc())
    session.commit()

    filters: list[ColumnElement[bool]] = [
        col(PayrollImportBatch.company_id) == company_id
    ]
    if month is not None:
        filters.append(col(PayrollImportBatch.month) == month.replace(day=1))
    if status is not None:
        filters.append(col(PayrollImportBatch.status) == status)

    statement = (
        select(PayrollImportBatch)
        .where(*filters)
        .order_by(
            col(PayrollImportBatch.created_at).desc(),
            col(PayrollImportBatch.id).desc(),
        )
    )
    count_statement = (
        select(func.count()).select_from(PayrollImportBatch).where(*filters)
    )
    batches, count = paginate(
        session, statement, count_statement, skip=skip, limit=limit
    )
    registry = import_columns.build_registry(session)
    now = get_datetime_utc()
    month_row = (
        month_state.existing_month(session, company_id, month)
        if month is not None
        else None
    )
    data = []
    for batch in batches:
        can_commit, blocked_reason = _commit_gate(
            session, batch, now=now, month_row=month_row
        )
        data.append(
            _batch_public(
                batch,
                registry=registry,
                can_commit=can_commit,
                blocked_reason=blocked_reason,
            )
        )
    return PayrollImportBatchesPublic(
        data=data,
        count=count,
        month=_month_context(
            session,
            company_id=company_id,
            month=month,
            month_row=month_row,
        )
        if month is not None
        else None,
    )


def _month_context(
    session: Session,
    *,
    company_id: uuid.UUID,
    month: date,
    month_row: PayrollMonth | None,
) -> ImportMonthContextPublic:
    overview = read_attendance_month_overview(
        session, company_id=company_id, month=month
    )
    scoped = import_columns.scoped_employees(
        session, company_id=company_id, month=month
    )
    sample: ImportMonthAttendanceSamplePublic | None = None
    if (
        overview.attendance_month_id is not None
        and overview.status is AttendanceMonthStatus.LOCKED
    ):
        for employee in scoped:
            values = overview.summaries.get(employee.id)
            if values is not None:
                sample = ImportMonthAttendanceSamplePublic(
                    employee_id=employee.id,
                    employee_no=employee.employee_no,
                    employee_name=employee.name,
                    values=attendance_values_text(values),
                )
                break
    active = _current_committed_for(session, company_id=company_id, month=month)
    attendance_status: AttendanceStatus
    if overview.attendance_month_id is None:
        attendance_status = "missing"
    elif overview.status is AttendanceMonthStatus.LOCKED:
        attendance_status = "locked"
    else:
        attendance_status = "unlocked"
    return ImportMonthContextPublic(
        month=month.strftime("%Y-%m"),
        exists=month_row is not None,
        status=month_row.status if month_row is not None else PayrollMonthStatus.DRAFT,
        input_version=month_row.input_version if month_row is not None else 0,
        active_batch_id=active.id if active is not None else None,
        attendance_status=attendance_status,
        attendance_month_id=overview.attendance_month_id,
        attendance_snapshot_version=overview.snapshot_version,
        attendance_locked_at=overview.locked_at,
        attendance_summary_count=len(overview.summaries),
        attendance_sample=sample,
    )


def read_mapping_template(
    session: Session, *, company_id: uuid.UUID
) -> PayrollImportMappingTemplatePublic:
    get_company_or_404(session, company_id)
    template = session.exec(
        select(PayrollImportMappingTemplate).where(
            col(PayrollImportMappingTemplate.company_id) == company_id
        )
    ).first()
    if template is None:
        raise DomainError(PayrollErrorCode.NOT_FOUND, TEMPLATE_NOT_FOUND_MESSAGE)
    return PayrollImportMappingTemplatePublic(
        company_id=template.company_id,
        column_mapping=template.column_mapping or {},
        created_at=template.created_at,
        updated_at=template.updated_at,
    )


def _get_batch_or_404(session: Session, batch_id: uuid.UUID) -> PayrollImportBatch:
    batch = session.get(PayrollImportBatch, batch_id)
    if batch is None:
        raise DomainError(PayrollErrorCode.NOT_FOUND, BATCH_NOT_FOUND_MESSAGE)
    return batch


def _get_batch_for_update(session: Session, batch_id: uuid.UUID) -> PayrollImportBatch:
    batch = session.exec(
        select(PayrollImportBatch)
        .where(col(PayrollImportBatch.id) == batch_id)
        .with_for_update()
    ).first()
    if batch is None:
        raise DomainError(PayrollErrorCode.NOT_FOUND, BATCH_NOT_FOUND_MESSAGE)
    return batch


def _current_committed(
    session: Session, batch: PayrollImportBatch
) -> PayrollImportBatch | None:
    return _current_committed_for(
        session, company_id=batch.company_id, month=batch.month
    )


def _current_committed_for(
    session: Session, *, company_id: uuid.UUID, month: date
) -> PayrollImportBatch | None:
    return session.exec(
        select(PayrollImportBatch).where(
            col(PayrollImportBatch.company_id) == company_id,
            col(PayrollImportBatch.month) == month.replace(day=1),
            col(PayrollImportBatch.status) == PayrollImportBatchStatus.COMMITTED,
        )
    ).first()


def _delete_batch_rows(session: Session, batch_id: uuid.UUID) -> int:
    rows = list(
        session.exec(
            select(PayrollImportBatchRow.id).where(
                col(PayrollImportBatchRow.batch_id) == batch_id
            )
        ).all()
    )
    if rows:
        session.exec(
            delete(PayrollImportBatchRow).where(col(PayrollImportBatchRow.id).in_(rows))
        )
    return len(rows)


def _cleanup_staging(session: Session, now: datetime) -> int:
    """Lazily discard expired previews and trim old audit payloads."""
    used = _expire_previews(session, now, budget=CLEANUP_ROW_BUDGET)
    remaining = CLEANUP_ROW_BUDGET - used
    if remaining > 0:
        used += _clear_old_superseded(session, now, budget=remaining)
    remaining = CLEANUP_ROW_BUDGET - used
    if remaining > 0:
        used += _delete_old_discarded(session, now, budget=remaining)
    return used


def _expire_previews(session: Session, now: datetime, *, budget: int) -> int:
    batches = list(
        session.exec(
            select(PayrollImportBatch)
            .where(
                col(PayrollImportBatch.status) == PayrollImportBatchStatus.PREVIEW,
                col(PayrollImportBatch.expires_at).is_not(None),
                col(PayrollImportBatch.expires_at) <= now,
            )
            .order_by(col(PayrollImportBatch.expires_at).asc())
        ).all()
    )
    deleted = 0
    for batch in batches:
        remaining = budget - deleted
        if remaining <= 0:
            break
        ids = list(
            session.exec(
                select(PayrollImportBatchRow.id)
                .where(col(PayrollImportBatchRow.batch_id) == batch.id)
                .limit(remaining)
            ).all()
        )
        if ids:
            session.exec(
                delete(PayrollImportBatchRow).where(
                    col(PayrollImportBatchRow.id).in_(ids)
                )
            )
            deleted += len(ids)
        still_has_rows = session.exec(
            select(func.count())
            .select_from(PayrollImportBatchRow)
            .where(col(PayrollImportBatchRow.batch_id) == batch.id)
        ).one()
        if still_has_rows == 0:
            batch.status = PayrollImportBatchStatus.DISCARDED
            batch.discarded_at = now
            batch.discard_reason = DISCARD_REASON_EXPIRED
            batch.expires_at = None
            session.add(batch)
    session.flush()
    return deleted


def _clear_old_superseded(session: Session, now: datetime, *, budget: int) -> int:
    if budget <= 0:
        return 0
    cutoff = now - SUPERSEDED_RAW_RETENTION
    batch_ids = list(
        session.exec(
            select(PayrollImportBatch.id).where(
                col(PayrollImportBatch.status) == PayrollImportBatchStatus.SUPERSEDED,
                col(PayrollImportBatch.superseded_at).is_not(None),
                col(PayrollImportBatch.superseded_at) <= cutoff,
            )
        ).all()
    )
    if not batch_ids:
        return 0
    rows = session.exec(
        select(PayrollImportBatchRow)
        .where(col(PayrollImportBatchRow.batch_id).in_(batch_ids))
        .limit(budget)
    ).all()
    for row in rows:
        row.raw_row = None
        row.error_code = None
        row.error_message = None
        row.warnings = None
        session.add(row)
    session.flush()
    return len(rows)


def _delete_old_discarded(session: Session, now: datetime, *, budget: int) -> int:
    if budget <= 0:
        return 0
    cutoff = now - DISCARDED_METADATA_RETENTION
    batch_ids = list(
        session.exec(
            select(PayrollImportBatch.id).where(
                col(PayrollImportBatch.status) == PayrollImportBatchStatus.DISCARDED,
                col(PayrollImportBatch.discarded_at).is_not(None),
                col(PayrollImportBatch.discarded_at) <= cutoff,
            )
        ).all()
    )
    deleted = 0
    for batch_id in batch_ids:
        if deleted >= budget:
            break
        session.exec(
            delete(PayrollImportBatchRow).where(
                col(PayrollImportBatchRow.batch_id) == batch_id
            )
        )
        session.exec(
            delete(PayrollImportBatch).where(col(PayrollImportBatch.id) == batch_id)
        )
        deleted += 1
    session.flush()
    return deleted
