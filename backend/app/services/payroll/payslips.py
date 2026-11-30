"""Single payslip PDF projection (spec 10.1, 10.2, and 12.3.12).

A payslip is a read-only projection of payroll results. ``official`` reads the
latest paid snapshot and is frozen once issued; ``preview`` reads the current
successful calculation run of a calculated/confirmed month and never switches
to another run. Layout follows the global field definition: visible fields are
grouped by category in display order, the three total fields become group
subtotals, and the bottom summary is the fixed four-cell
应发工资/本期社保/本期个税/实发工资 block. The document is rendered server-side
with WeasyPrint and the vendored Noto Sans SC fonts.

Every request writes exactly one ``payroll_export`` audit row with the
operator, scope, data source, and outcome. Amounts are never recorded.
"""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal

from jinja2 import Environment, FileSystemLoader, select_autoescape
from sqlmodel import Session, col, select
from weasyprint import HTML
from weasyprint.text.fonts import FontConfiguration

from app.core.errors import DomainError
from app.enums import (
    PayrollExportStatus,
    PayrollExportType,
    PayrollMonthStatus,
    SalaryFieldCategory,
)
from app.models import (
    Department,
    Employee,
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
from app.services.payroll.export_render import content_disposition
from app.services.payroll.formula.catalog import FieldFormat, field_format

PayslipMode = Literal["official", "preview"]

PDF_MEDIA_TYPE = "application/pdf"
PAYSLIP_TEMPLATE_VERSION = "payslip-v1"

GROUP_ORDER: tuple[SalaryFieldCategory, ...] = (
    SalaryFieldCategory.EARNING,
    SalaryFieldCategory.ADDON,
    SalaryFieldCategory.DEDUCTION,
    SalaryFieldCategory.REFERENCE,
)

GROUP_LABELS: dict[SalaryFieldCategory, str] = {
    SalaryFieldCategory.EARNING: "计薪项",
    SalaryFieldCategory.ADDON: "加减项",
    SalaryFieldCategory.DEDUCTION: "代扣项",
    SalaryFieldCategory.REFERENCE: "参考项",
}

# The payslip document contract is mirrored by the frontend page:
# frontend/src/components/Payroll/payslips/payslip-format.ts. Change the
# subtotal keys, summary cells, and display formats in both tiers together.
SUBTOTAL_FIELD_BY_CATEGORY: dict[SalaryFieldCategory, str] = {
    SalaryFieldCategory.EARNING: "normal_pay",
    SalaryFieldCategory.ADDON: "addon_sum",
    SalaryFieldCategory.DEDUCTION: "deduct_sum",
}

SUMMARY_FIELDS: tuple[tuple[str, str], ...] = (
    ("gross", "应发工资"),
    ("social_this", "本期社保"),
    ("tax", "本期个税"),
    ("net", "实发工资"),
)

PREVIEWABLE_STATUSES = frozenset(
    {PayrollMonthStatus.CALCULATED, PayrollMonthStatus.CONFIRMED}
)

TEMPLATE_DIR = Path(__file__).resolve().parent / "templates"
FONT_DIR = Path(__file__).resolve().parents[3] / "assets" / "fonts"

_ENVIRONMENT = Environment(
    loader=FileSystemLoader(TEMPLATE_DIR),
    autoescape=select_autoescape(["html"]),
)

_CONTROL_CHARACTERS = re.compile(r"[\x00-\x1f\x7f]")
_ASCII_UNSAFE = re.compile(r"[^A-Za-z0-9._-]+")


@dataclass(frozen=True, slots=True)
class PayslipField:
    field_key: str
    label: str
    value: str
    format: FieldFormat


@dataclass(frozen=True, slots=True)
class PayslipGroup:
    category: SalaryFieldCategory
    label: str
    fields: list[PayslipField]
    subtotal: PayslipField | None
    subtotal_label: str | None


@dataclass(frozen=True, slots=True)
class PayslipSummaryCell:
    field_key: str
    label: str
    value: str


@dataclass(frozen=True, slots=True)
class PayslipView:
    mode: PayslipMode
    company_name: str
    month_label: str
    employee_name: str
    employee_no: str
    dept_name: str
    position_name: str
    month_status_label: str
    payment_date: str | None
    needs_recalc: bool
    latest_run_failed: bool
    groups: list[PayslipGroup]
    summary: list[PayslipSummaryCell]
    generated_at: str

    @property
    def official(self) -> bool:
        return self.mode == "official"


@dataclass(frozen=True, slots=True)
class PayslipDocument:
    content: bytes
    html: str
    page_count: int
    filename: str
    ascii_filename: str


@dataclass(frozen=True, slots=True)
class _FieldEntry:
    field_key: str
    label: str
    category: SalaryFieldCategory
    display_order: int
    visible: bool
    value: str
    format: FieldFormat


@dataclass(frozen=True, slots=True)
class _AuditContext:
    company_id: uuid.UUID
    month: date
    actor: User
    mode: PayslipMode
    snapshot: PayrollMonthSnapshot | None
    calc_run_id: uuid.UUID | None
    month_status: PayrollMonthStatus
    employee_id: uuid.UUID


def _display_value(raw: str | Decimal, display_format: FieldFormat) -> str:
    """Format one value with the payslip's display scale and separators."""
    try:
        value = Decimal(str(raw))
    except ArithmeticError, ValueError:
        value = Decimal("0")
    if not value.is_finite():
        value = Decimal("0")
    if value == 0:
        value = abs(value)
    if display_format == "money":
        return f"{value:,.2f}"
    if display_format == "days":
        return f"{value:,.1f}"
    if display_format == "hours":
        return f"{value:,.2f}"
    text = format(value, "f")
    if "." in text:
        text = text.rstrip("0").rstrip(".")
    return "0" if text in {"", "-0"} else text


def _group_fields(
    entries: Iterable[_FieldEntry], totals: Mapping[str, str]
) -> list[PayslipGroup]:
    grouped: dict[SalaryFieldCategory, list[_FieldEntry]] = {
        category: [] for category in GROUP_ORDER
    }
    for entry in entries:
        if not entry.visible or entry.category not in grouped:
            continue
        grouped[entry.category].append(entry)

    groups: list[PayslipGroup] = []
    for category in GROUP_ORDER:
        fields = [
            PayslipField(
                field_key=entry.field_key,
                label=entry.label,
                value=_display_value(entry.value, entry.format),
                format=entry.format,
            )
            for entry in sorted(
                grouped[category], key=lambda item: (item.display_order, item.field_key)
            )
        ]
        subtotal_key = SUBTOTAL_FIELD_BY_CATEGORY.get(category)
        subtotal: PayslipField | None = None
        subtotal_label: str | None = None
        if subtotal_key is not None:
            subtotal_label = f"{GROUP_LABELS[category]}小计"
            subtotal = PayslipField(
                field_key=subtotal_key,
                label=subtotal_label,
                value=_display_value(totals.get(subtotal_key, "0"), "money"),
                format="money",
            )
        if fields or subtotal is not None:
            groups.append(
                PayslipGroup(
                    category=category,
                    label=GROUP_LABELS[category],
                    fields=fields,
                    subtotal=subtotal,
                    subtotal_label=subtotal_label,
                )
            )
    return groups


def _summary(totals: Mapping[str, str]) -> list[PayslipSummaryCell]:
    return [
        PayslipSummaryCell(
            field_key=field_key,
            label=label,
            value=_display_value(totals.get(field_key, "0"), "money"),
        )
        for field_key, label in SUMMARY_FIELDS
    ]


def _font_face_css() -> str:
    """Use vendored fonts when present; production falls back to fontconfig."""
    regular = FONT_DIR / "NotoSansSC-Regular.ttf"
    bold = FONT_DIR / "NotoSansSC-Bold.ttf"
    if not regular.exists() or not bold.exists():
        return ""
    return (
        '@font-face { font-family: "PayrollSans"; '
        f'src: url("{regular.as_uri()}"); font-weight: 400; }}\n'
        '@font-face { font-family: "PayrollSans"; '
        f'src: url("{bold.as_uri()}"); font-weight: 700; }}'
    )


def render_payslip_html(view: PayslipView) -> str:
    """Render the A4 payslip HTML used for both the preview and the PDF."""
    return _ENVIRONMENT.get_template("payslip.html").render(
        view=view, font_face_css=_font_face_css()
    )


def render_merged_payslip_html(views: list[PayslipView]) -> str:
    """Render one HTML document with one payslip page per employee.

    The merged batch reuses the single-payslip markup and embeds the font once
    for the whole document; no PDF-merging library is involved.
    """
    return _ENVIRONMENT.get_template("payslip_merged.html").render(
        views=views,
        month_label=views[0].month_label if views else "",
        font_face_css=_font_face_css(),
    )


def render_merged_payslip_pdf(views: list[PayslipView]) -> tuple[bytes, int]:
    """Render all employees into one PDF, one page per employee by default."""
    return render_payslip_pdf(render_merged_payslip_html(views))


def snapshot_entry(
    payload: Mapping[str, Any], *, employee_id: uuid.UUID
) -> Mapping[str, Any] | None:
    """Return one employee's frozen snapshot entry, if present."""
    return _snapshot_employee(payload, employee_id=employee_id)


def official_view(
    *,
    company_name: str,
    month_label: str,
    entry: Mapping[str, Any],
    snapshot: PayrollMonthSnapshot,
) -> PayslipView:
    """Build the official document view from one paid snapshot entry."""
    return _official_view(
        company_name=company_name,
        month_label=month_label,
        entry=entry,
        snapshot=snapshot,
    )


def preview_view(
    session: Session,
    *,
    company_name: str,
    month_label: str,
    result: PayrollResult,
    employee: Employee,
    month_public: PayrollMonthPublic,
) -> PayslipView:
    """Build the preview document view from one current result row."""
    return _preview_view(
        session,
        company_name=company_name,
        month_label=month_label,
        result=result,
        employee=employee,
        month_public=month_public,
    )


def render_payslip_pdf(html: str) -> tuple[bytes, int]:
    """Render the PDF and report its page count without a PDF parsing library."""
    font_config = FontConfiguration()
    document = HTML(string=html, base_url=str(TEMPLATE_DIR)).render(
        font_config=font_config
    )
    return document.write_pdf(), len(document.pages)


def _sanitize_component(value: str, *, ascii_only: bool = False) -> str:
    cleaned = value.replace("/", "-").replace("\\", "-")
    cleaned = cleaned.replace("..", "")
    cleaned = _CONTROL_CHARACTERS.sub("", cleaned).strip()
    if ascii_only:
        cleaned = _ASCII_UNSAFE.sub("-", cleaned).strip("-")
    return cleaned or "employee"


def payslip_filename(
    month: date, *, employee_no: str, employee_name: str
) -> tuple[str, str]:
    """Chinese download name plus its ASCII fallback."""
    period = month.strftime("%Y-%m")
    name = _sanitize_component(employee_name)
    number = _sanitize_component(employee_no)
    filename = f"工资条-{period}-{number}-{name}.pdf"
    ascii_filename = (
        f"payslip-{period}-{_sanitize_component(employee_no, ascii_only=True)}.pdf"
    )
    return filename, ascii_filename


def payslip_headers(document: PayslipDocument) -> dict[str, str]:
    return {
        "Content-Disposition": content_disposition(
            document.filename, document.ascii_filename
        ),
        "Cache-Control": "no-store",
    }


def _employee_in_company(
    session: Session, *, employee_id: uuid.UUID, company_id: uuid.UUID
) -> Employee:
    employee = session.get(Employee, employee_id)
    if employee is None:
        raise DomainError(PayrollErrorCode.NOT_FOUND, "员工不存在")
    department = session.get(Department, employee.dept_id)
    if department is None or department.company_id != company_id:
        # Cross-company ids are indistinguishable from missing ids (12.1).
        raise DomainError(PayrollErrorCode.NOT_FOUND, "员工不存在")
    return employee


def _official_entries(entry: Mapping[str, Any]) -> list[_FieldEntry]:
    raw_fields = entry.get("fields")
    if not isinstance(raw_fields, Mapping):
        return []
    entries: list[_FieldEntry] = []
    for field_key, raw in raw_fields.items():
        if not isinstance(raw, Mapping):
            continue
        try:
            category = SalaryFieldCategory(str(raw.get("category")))
        except ValueError:
            continue
        entries.append(
            _FieldEntry(
                field_key=str(field_key),
                label=str(raw.get("label", field_key)),
                category=category,
                display_order=int(raw.get("display_order", 0)),
                visible=bool(raw.get("visible", True)),
                value=str(raw.get("value", "0")),
                format=field_format(str(field_key), category),
            )
        )
    return entries


def _snapshot_employee(
    payload: Mapping[str, Any], *, employee_id: uuid.UUID
) -> Mapping[str, Any] | None:
    results = payload.get("results")
    if not isinstance(results, list):
        return None
    for raw in results:
        if isinstance(raw, Mapping) and str(raw.get("employee_id")) == str(employee_id):
            return raw
    return None


def _official_view(
    *,
    company_name: str,
    month_label: str,
    entry: Mapping[str, Any],
    snapshot: PayrollMonthSnapshot,
) -> PayslipView:
    entries = _official_entries(entry)
    totals_raw = entry.get("totals")
    totals = {
        str(key): str(value)
        for key, value in (
            totals_raw.items() if isinstance(totals_raw, Mapping) else []
        )
    }
    # Summary cells are field values, not only total-category values:
    # social_this and tax are deduction fields. The totals map alone would
    # render both as zero.
    values = {field.field_key: field.value for field in entries}
    paid_at = snapshot.paid_at.astimezone(SHANGHAI).strftime("%Y-%m-%d")
    return PayslipView(
        mode="official",
        company_name=str(entry.get("company_name") or company_name),
        month_label=month_label,
        employee_name=str(entry.get("employee_name", "")),
        employee_no=str(entry.get("employee_no", "")),
        dept_name=str(entry.get("dept_name", "")),
        position_name=str(entry.get("position_name", "")),
        month_status_label="已发放",
        payment_date=paid_at,
        needs_recalc=False,
        latest_run_failed=False,
        groups=_group_fields(entries, totals),
        summary=_summary(values),
        generated_at=datetime.now(SHANGHAI).strftime("%Y-%m-%d %H:%M:%S"),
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


def _stored_values(
    session: Session, result_ids: list[uuid.UUID]
) -> dict[uuid.UUID, dict[uuid.UUID, Decimal]]:
    if not result_ids:
        return {}
    grouped: dict[uuid.UUID, dict[uuid.UUID, Decimal]] = {}
    for value in session.exec(
        select(PayrollResultValue).where(
            col(PayrollResultValue.result_id).in_(result_ids)
        )
    ).all():
        grouped.setdefault(value.result_id, {})[value.field_def_id] = value.value
    return grouped


def _entries_from_stored(
    field_rows: list[SalaryFieldDef],
    stored: Mapping[uuid.UUID, Decimal],
) -> tuple[list[_FieldEntry], dict[str, str]]:
    entries: list[_FieldEntry] = []
    totals: dict[str, str] = {}
    for field in field_rows:
        display_format = field_format(field.field_key, field.category)
        value = stored.get(field.id, Decimal("0"))
        entries.append(
            _FieldEntry(
                field_key=field.field_key,
                label=field.label,
                category=field.category,
                display_order=field.display_order,
                visible=field.visible,
                value=str(value),
                format=display_format,
            )
        )
        if field.category is SalaryFieldCategory.TOTAL:
            totals[field.field_key] = snapshot_service.present_value_for(
                field.field_key, field.category, value
            )
    return entries, totals


def _current_entries(
    session: Session, *, result: PayrollResult
) -> tuple[list[_FieldEntry], dict[str, str]]:
    field_rows = _active_field_rows(session)
    stored = _stored_values(session, [result.id])
    return _entries_from_stored(field_rows, stored.get(result.id, {}))


def _preview_view_from_entries(
    *,
    company_name: str,
    month_label: str,
    result: PayrollResult,
    employee: Employee,
    month_public: PayrollMonthPublic,
    entries: list[_FieldEntry],
    totals: dict[str, str],
) -> PayslipView:
    values = {field.field_key: field.value for field in entries}
    return PayslipView(
        mode="preview",
        company_name=company_name,
        month_label=month_label,
        employee_name=employee.name,
        employee_no=employee.employee_no,
        dept_name=result.dept_name,
        position_name=result.position_name,
        month_status_label=PAYROLL_MONTH_STATUS_LABELS[month_public.status],
        payment_date=None,
        needs_recalc=bool(month_public.needs_recalc),
        latest_run_failed=bool(month_public.latest_run_failed),
        groups=_group_fields(entries, totals),
        summary=_summary(values),
        generated_at=datetime.now(SHANGHAI).strftime("%Y-%m-%d %H:%M:%S"),
    )


def _preview_view(
    session: Session,
    *,
    company_name: str,
    month_label: str,
    result: PayrollResult,
    employee: Employee,
    month_public: PayrollMonthPublic,
) -> PayslipView:
    entries, totals = _current_entries(session, result=result)
    return _preview_view_from_entries(
        company_name=company_name,
        month_label=month_label,
        result=result,
        employee=employee,
        month_public=month_public,
        entries=entries,
        totals=totals,
    )


def build_preview_views(
    session: Session,
    *,
    company_name: str,
    month_label: str,
    results: list[PayrollResult],
    employees: Mapping[uuid.UUID, Employee],
    month_public: PayrollMonthPublic,
) -> list[PayslipView]:
    """Build preview views for a batch with one field/value query pair.

    ``preview_view`` is convenient for one employee; a batch must not repeat
    its field and value queries per employee (spec 15.2 and ADR-0012).
    """
    if not results:
        return []
    field_rows = _active_field_rows(session)
    stored = _stored_values(session, [result.id for result in results])
    views: list[PayslipView] = []
    for result in results:
        entries, totals = _entries_from_stored(
            field_rows, stored.get(result.id, {})
        )
        views.append(
            _preview_view_from_entries(
                company_name=company_name,
                month_label=month_label,
                result=result,
                employee=employees[result.employee_id],
                month_public=month_public,
                entries=entries,
                totals=totals,
            )
        )
    return views


def _record_export(
    session: Session,
    context: _AuditContext,
    *,
    status: PayrollExportStatus,
    error_code: str | None = None,
    error_message: str | None = None,
) -> None:
    now = get_datetime_utc()
    scope = {"employee_id": str(context.employee_id)}
    digest = hashlib.sha256(
        json.dumps(scope, sort_keys=True, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    succeeded = status is PayrollExportStatus.SUCCEEDED
    row = PayrollExport(
        company_id=context.company_id,
        month=context.month.replace(day=1),
        export_type=PayrollExportType.PAYSLIP_SINGLE,
        format="pdf",
        mode=context.mode,
        # Exactly one data source: the paid snapshot or the pinned run.
        snapshot_id=(
            context.snapshot.id
            if context.mode == "official" and context.snapshot is not None
            else None
        ),
        snapshot_version=(
            context.snapshot.version
            if context.mode == "official" and context.snapshot is not None
            else None
        ),
        calc_run_id=context.calc_run_id if context.mode == "preview" else None,
        month_status_at_creation=context.month_status.value,
        filter=scope,
        filter_hash=digest,
        employee_count=1 if succeeded else 0,
        status=status,
        progress_done=1 if succeeded else 0,
        progress_total=1 if succeeded else 0,
        error_code=error_code,
        error_message=error_message,
        created_at=now,
        started_at=now,
        finished_at=now,
        operator_id=context.actor.id,
        operator_name=user_display_name(context.actor),
        template_version=PAYSLIP_TEMPLATE_VERSION,
    )
    session.add(row)
    session.commit()


def _fail(
    session: Session,
    *,
    code: PayrollErrorCode,
    context: _AuditContext,
    message: str | None = None,
    cause: Exception | None = None,
) -> None:
    text = message or PAYROLL_ERROR_MESSAGES[code]
    _record_export(
        session,
        context,
        status=PayrollExportStatus.FAILED,
        error_code=code.value,
        error_message=text,
    )
    if cause is not None:
        raise DomainError(code, text) from cause
    raise DomainError(code, text)


def _resolve_mode(
    requested: PayslipMode | None,
    snapshot: PayrollMonthSnapshot | None,
) -> PayslipMode:
    if requested is not None:
        return requested
    return "official" if snapshot is not None else "preview"


def generate_payslip(
    session: Session,
    *,
    company_id: uuid.UUID,
    month: date,
    employee_id: uuid.UUID,
    actor: User,
    mode: PayslipMode | None = None,
    pinned_calc_run_id: uuid.UUID | None = None,
) -> PayslipDocument:
    """Build, render, and audit one single-employee payslip.

    ``mode=None`` chooses official when a paid snapshot exists and preview
    otherwise. Preview is pinned to the current successful run; a caller may
    pass ``pinned_calc_run_id`` to fail with ``source_changed`` rather than
    silently render a newer run.
    """
    company = get_company_or_404(session, company_id)
    month_start = month.replace(day=1)
    month_row = month_state.existing_month(session, company_id, month_start)
    month_public = month_service.get_month(
        session, company_id=company_id, month=month_start
    )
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
    resolved_mode = _resolve_mode(mode, snapshot)
    month_status = month_public.status
    audit = _AuditContext(
        company_id=company_id,
        month=month_start,
        actor=actor,
        mode=resolved_mode,
        snapshot=snapshot,
        calc_run_id=success_run.id if success_run is not None else None,
        month_status=month_status,
        employee_id=employee_id,
    )

    try:
        employee = _employee_in_company(
            session, employee_id=employee_id, company_id=company_id
        )
    except DomainError as error:
        _fail(
            session,
            code=PayrollErrorCode.NOT_FOUND,
            context=audit,
            message=error.message,
        )

    month_label = month_start.strftime("%Y-%m")
    if resolved_mode == "official":
        if snapshot is None:
            _fail(session, code=PayrollErrorCode.NO_PAID_SNAPSHOT, context=audit)
        assert snapshot is not None
        entry = _snapshot_employee(snapshot.payload or {}, employee_id=employee_id)
        if entry is None:
            _fail(
                session,
                code=PayrollErrorCode.EMPLOYEE_NOT_IN_SCOPE,
                context=audit,
            )
        assert entry is not None
        view = _official_view(
            company_name=company.company_name,
            month_label=month_label,
            entry=entry,
            snapshot=snapshot,
        )
    else:
        if month_row is None or success_run is None:
            _fail(session, code=PayrollErrorCode.NO_SUCCESSFUL_RUN, context=audit)
        assert month_row is not None and success_run is not None
        if month_status not in PREVIEWABLE_STATUSES:
            _fail(session, code=PayrollErrorCode.MONTH_NOT_PREVIEWABLE, context=audit)
        if pinned_calc_run_id is not None and pinned_calc_run_id != success_run.id:
            _fail(session, code=PayrollErrorCode.SOURCE_CHANGED, context=audit)
        result = session.exec(
            select(PayrollResult).where(
                col(PayrollResult.payroll_month_id) == month_row.id,
                col(PayrollResult.company_id) == company_id,
                col(PayrollResult.employee_id) == employee_id,
            )
        ).first()
        if result is None:
            _fail(
                session,
                code=PayrollErrorCode.EMPLOYEE_NOT_IN_SCOPE,
                context=audit,
            )
        assert result is not None
        view = _preview_view(
            session,
            company_name=company.company_name,
            month_label=month_label,
            result=result,
            employee=employee,
            month_public=month_public,
        )
        # Re-verify the pinned run immediately before rendering. A
        # recalculation between resolution and render must fail instead
        # of silently switching sources.
        session.expire_all()
        current_run = calc_context.last_successful_run(session, month_row.id)
        current_month = session.get(PayrollMonth, month_row.id)
        if (
            current_run is None
            or current_run.id != success_run.id
            or current_month is None
            or current_month.status not in PREVIEWABLE_STATUSES
        ):
            _fail(session, code=PayrollErrorCode.SOURCE_CHANGED, context=audit)

    html = render_payslip_html(view)
    try:
        content, page_count = render_payslip_pdf(html)
    except Exception as error:  # noqa: BLE001 - audit any renderer failure
        _fail(
            session,
            code=PayrollErrorCode.ARTIFACT_WRITE_FAILED,
            context=audit,
            cause=error,
        )

    _record_export(session, audit, status=PayrollExportStatus.SUCCEEDED)
    filename, ascii_filename = payslip_filename(
        month_start,
        employee_no=view.employee_no,
        employee_name=view.employee_name,
    )
    return PayslipDocument(
        content=content,
        html=html,
        page_count=page_count,
        filename=filename,
        ascii_filename=ascii_filename,
    )


__all__ = [
    "PAYSLIP_TEMPLATE_VERSION",
    "PDF_MEDIA_TYPE",
    "PayslipDocument",
    "PayslipGroup",
    "PayslipMode",
    "PayslipSummaryCell",
    "PayslipView",
    "build_preview_views",
    "generate_payslip",
    "official_view",
    "payslip_headers",
    "preview_view",
    "render_merged_payslip_html",
    "render_merged_payslip_pdf",
    "render_payslip_html",
    "render_payslip_pdf",
    "snapshot_entry",
]
