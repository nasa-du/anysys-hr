"""Payroll import column registry, header mapping, and numeric parsing.

The file contract accepts only the nine payroll-owned system fields plus
enabled custom import fields (spec 7.4). Attendance-owned columns, plan /
formula / fixed columns, and unknown columns are recognized and ignored with
warnings. The low-level file parsing is the shared, feature-neutral parser in
``app.services.importing``; this module owns the payroll vocabulary.
"""

import unicodedata
import uuid
from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Literal

from sqlalchemy import ColumnElement
from sqlmodel import Session, col, select

from app.core.errors import DomainError
from app.enums import EmployeeStatus, SalaryFieldCalcMode, SalaryFieldCategory
from app.models import Department, Employee
from app.services.importing.header import (
    ColumnRef,
    FieldSpec,
    detect_header,
    normalize_header,
)
from app.services.importing.parsing import ParsedSheet, SourceRow
from app.services.payroll import field_catalog
from app.services.payroll.errors import (
    ImportRowErrorCode,
    ImportWarningCode,
    PayrollErrorCode,
)

PAYROLL_IMPORT_FIELD_KEYS: tuple[str, ...] = (
    "phone_allowance",
    "car_allowance",
    "other_addon",
    "production_bonus",
    "commission",
    "admin_deduct",
    "social_this",
    "tax",
    "paid_advance",
)

ATTENDANCE_FIELD_KEYS: tuple[str, ...] = (
    "weekday_full",
    "weekend_full",
    "weekday_attended",
    "weekend_attended",
    "paid_leave_days",
    "ot_weekday_hours",
    "ot_weekend_hours",
    "ot_holiday_hours",
    "attendance_deduct",
)

EMPLOYEE_NO = "employee_no"
EMPLOYEE_NAME = "employee_name"

MAX_AMOUNT = Decimal("1000000000000")
DECIMAL_QUANTUM = Decimal("0.01")

# System aliases follow spec 7.4. Field labels and keys are added from the
# database so a renamed label keeps working as an alias for the old spelling.
SYSTEM_ALIASES: dict[str, tuple[str, ...]] = {
    EMPLOYEE_NO: ("工号", "员工编号", "员工工号", "employee_no"),
    EMPLOYEE_NAME: ("姓名", "员工姓名", "employee_name"),
    "phone_allowance": ("话费", "电话补贴", "phone"),
    "car_allowance": ("车补", "交通补贴", "car"),
    "other_addon": ("其他", "其它", "other"),
    "production_bonus": ("生产奖", "生产奖金", "production"),
    "commission": ("提成", "commission"),
    "admin_deduct": ("行政扣减", "行政扣款", "admin_deduct"),
    "social_this": ("本期社保", "社保", "social_this"),
    "tax": ("本期个税", "个税", "tax_this", "tax"),
    "paid_advance": (
        "已发",
        "已发提成",
        "已发奖金",
        "已发工资",
        "paid_advance",
    ),
    "weekday_full": ("工作日满勤", "weekday_full"),
    "weekend_full": ("周末满勤", "weekend_full"),
    "weekday_attended": ("工作日出勤", "weekday_attended"),
    "weekend_attended": ("周末出勤", "weekend_attended"),
    "paid_leave_days": ("带薪假天数", "带薪天数", "paid_leave_days"),
    "ot_weekday_hours": ("工作日加班", "工作日加班小时", "ot_weekday_hours"),
    "ot_weekend_hours": ("周末加班", "周末加班小时", "ot_weekend_hours"),
    "ot_holiday_hours": ("节假日加班", "节假日加班小时", "ot_holiday_hours"),
    "attendance_deduct": ("考勤扣款", "attendance_deduct"),
}

ColumnKind = Literal[
    "employee_no",
    "employee_name",
    "importable",
    "attendance",
    "non_importable",
]


@dataclass(frozen=True)
class ColumnSpec:
    field_key: str
    label: str
    category: SalaryFieldCategory
    kind: Literal["importable", "attendance", "non_importable"]


@dataclass(frozen=True)
class ColumnRegistry:
    specs: dict[str, ColumnSpec]
    aliases: dict[str, str]
    field_specs: dict[str, FieldSpec]

    @property
    def importable(self) -> list[ColumnSpec]:
        return [spec for spec in self.specs.values() if spec.kind == "importable"]

    def kind(self, field_key: str) -> ColumnKind | None:
        if field_key == EMPLOYEE_NO:
            return "employee_no"
        if field_key == EMPLOYEE_NAME:
            return "employee_name"
        spec = self.specs.get(field_key)
        return spec.kind if spec is not None else None


@dataclass(frozen=True)
class IgnoredColumn:
    column: str
    kind: Literal["attendance", "non_importable", "unknown"]
    field_key: str | None
    warning_code: ImportWarningCode


@dataclass(frozen=True)
class DetectedPayrollTable:
    header_columns: list[str]
    header_row_number: int
    data_rows: list[SourceRow]
    mapping: dict[str, ColumnRef]
    importable_fields: tuple[str, ...]
    ignored_columns: list[IgnoredColumn]

    @property
    def mapping_snapshot(self) -> dict[str, str]:
        return {field: ref.column for field, ref in self.mapping.items()}

    @property
    def employee_no_column(self) -> ColumnRef:
        return self.mapping[EMPLOYEE_NO]

    @property
    def employee_name_column(self) -> ColumnRef | None:
        return self.mapping.get(EMPLOYEE_NAME)


class ImportValueError(Exception):
    """A row-level numeric error with a stable code and Chinese message."""

    def __init__(self, code: ImportRowErrorCode, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class ParsedAmount:
    value: Decimal
    warnings: tuple[ImportWarningCode, ...] = ()


def _aliases_for(field_key: str, label: str) -> tuple[str, ...]:
    aliases = SYSTEM_ALIASES.get(field_key, ())
    return tuple(dict.fromkeys((label, field_key, *aliases)))


def build_registry(session: Session) -> ColumnRegistry:
    """Build the current company-independent column vocabulary from field defs."""
    specs: dict[str, ColumnSpec] = {}
    field_specs: dict[str, FieldSpec] = {
        EMPLOYEE_NO: FieldSpec(
            required=True, aliases=_aliases_for(EMPLOYEE_NO, "工号")
        ),
        EMPLOYEE_NAME: FieldSpec(
            required=False, aliases=_aliases_for(EMPLOYEE_NAME, "姓名")
        ),
    }
    aliases: dict[str, str] = {
        normalize_header(alias): EMPLOYEE_NO for alias in SYSTEM_ALIASES[EMPLOYEE_NO]
    }
    aliases.update(
        {
            normalize_header(alias): EMPLOYEE_NAME
            for alias in SYSTEM_ALIASES[EMPLOYEE_NAME]
        }
    )
    for row in field_catalog.load_field_rows(session):
        if row.field_key in ATTENDANCE_FIELD_KEYS:
            kind: Literal["importable", "attendance", "non_importable"] = "attendance"
        elif row.calc_mode is SalaryFieldCalcMode.IMPORT and row.is_active:
            kind = "importable"
        else:
            kind = "non_importable"
        specs[row.field_key] = ColumnSpec(
            field_key=row.field_key,
            label=row.label,
            category=row.category,
            kind=kind,
        )
        field_aliases = _aliases_for(row.field_key, row.label)
        field_specs[row.field_key] = FieldSpec(required=False, aliases=field_aliases)
        for alias in field_aliases:
            normalized = normalize_header(alias)
            # First definition wins so importable labels keep priority.
            aliases.setdefault(normalized, row.field_key)
    return ColumnRegistry(specs=specs, aliases=aliases, field_specs=field_specs)


def _ignored_columns(
    header_columns: list[str],
    mapping: dict[str, ColumnRef],
    registry: ColumnRegistry,
) -> list[IgnoredColumn]:
    """Classify every column that does not write a payroll-owned value."""
    used = {
        ref.index
        for field, ref in mapping.items()
        if registry.kind(field) in {"employee_no", "employee_name", "importable"}
    }
    mapped_by_index = {ref.index: field for field, ref in mapping.items()}
    ignored: list[IgnoredColumn] = []
    for index, column in enumerate(header_columns):
        if index in used:
            continue
        field_key = mapped_by_index.get(index) or registry.aliases.get(
            normalize_header(column)
        )
        kind = registry.kind(field_key) if field_key is not None else None
        if kind == "attendance":
            ignored.append(
                IgnoredColumn(
                    column=column,
                    kind="attendance",
                    field_key=field_key,
                    warning_code=ImportWarningCode.ATTENDANCE_COLUMN_IGNORED,
                )
            )
        elif field_key is not None:
            ignored.append(
                IgnoredColumn(
                    column=column,
                    kind="non_importable",
                    field_key=field_key,
                    warning_code=ImportWarningCode.NON_IMPORTABLE_COLUMN_IGNORED,
                )
            )
        else:
            ignored.append(
                IgnoredColumn(
                    column=column,
                    kind="unknown",
                    field_key=None,
                    warning_code=ImportWarningCode.UNKNOWN_COLUMN_IGNORED,
                )
            )
    return ignored


def detect_table(
    rows: list[SourceRow],
    registry: ColumnRegistry,
    *,
    overrides: dict[str, str | int | None] | None = None,
) -> DetectedPayrollTable:
    """Detect the header and resolve the payroll mapping with the shared parser.

    Every recognized field is mapped (so the preview can explain attendance
    and non-importable columns); only employee identifiers and active import
    fields write values.
    """
    shared = detect_header(
        ParsedSheet(rows=rows),
        registry.field_specs,
        overrides=overrides,
        duplicate_error_code=PayrollErrorCode.DUPLICATE_COLUMN_MAPPING,
        duplicate_source_fatal=True,
    )
    if not any(registry.kind(field) == "importable" for field in shared.mapping):
        raise DomainError(
            PayrollErrorCode.NO_IMPORTABLE_COLUMNS,
            "文件没有可导入的薪资列",
        )
    return DetectedPayrollTable(
        header_columns=shared.header_columns,
        header_row_number=shared.header_row_number,
        data_rows=shared.data_rows,
        mapping=shared.mapping,
        importable_fields=tuple(
            field for field in shared.mapping if registry.kind(field) == "importable"
        ),
        ignored_columns=_ignored_columns(
            shared.header_columns, shared.mapping, registry
        ),
    )


def ignored_columns_for(
    header_columns: list[str],
    mapping_snapshot: dict[str, str],
    registry: ColumnRegistry,
) -> list[IgnoredColumn]:
    """Rebuild the ignored-column list from a stored batch snapshot."""
    index_by_column: dict[str, int] = {}
    for index, column in enumerate(header_columns):
        index_by_column.setdefault(column, index)
    mapping = {
        field: ColumnRef(column=column, index=index_by_column[column])
        for field, column in mapping_snapshot.items()
        if column in index_by_column
    }
    return _ignored_columns(header_columns, mapping, registry)


_FORM_CHARS = str.maketrans({"¥": None, "￥": None, ",": None})


def parse_amount(raw: str, *, category: SalaryFieldCategory) -> ParsedAmount:
    """Parse one amount cell using the sign, scale, and range rules of 7.10."""
    text = unicodedata.normalize("NFKC", raw).strip()
    if not text:
        return ParsedAmount(value=Decimal("0.00"))
    text = text.translate(_FORM_CHARS).strip()
    if not text or text in {"+", "-", ".", "+.", "-."}:
        raise ImportValueError(
            ImportRowErrorCode.INVALID_NUMBER,
            f"「{raw}」不是有效数字",
        )
    sign = ""
    if text[0] in "+-":
        sign, text = text[0], text[1:]
    if not text or not text.replace(".", "", 1).isdigit():
        raise ImportValueError(
            ImportRowErrorCode.INVALID_NUMBER,
            f"「{raw}」不是有效数字",
        )
    if text.count(".") > 1:
        raise ImportValueError(
            ImportRowErrorCode.INVALID_NUMBER,
            f"「{raw}」不是有效数字",
        )
    decimal_places = len(text.split(".", 1)[1]) if "." in text else 0
    if decimal_places > 2:
        raise ImportValueError(
            ImportRowErrorCode.IMPORT_VALUE_SCALE,
            f"「{raw}」超过两位小数",
        )
    value = Decimal(f"{sign}{text}")
    if not value.is_finite():
        raise ImportValueError(
            ImportRowErrorCode.INVALID_RANGE,
            f"「{raw}」超出允许范围",
        )
    if abs(value) >= MAX_AMOUNT:
        raise ImportValueError(
            ImportRowErrorCode.INVALID_RANGE,
            f"「{raw}」超出允许范围",
        )
    warnings: tuple[ImportWarningCode, ...] = ()
    if category is SalaryFieldCategory.DEDUCTION and value > 0:
        value = -value
        warnings = (ImportWarningCode.SIGN_NORMALIZED,)
    return ParsedAmount(value=value.quantize(DECIMAL_QUANTUM), warnings=warnings)


def month_bounds(month: date) -> tuple[date, date]:
    start = month.replace(day=1)
    if start.month == 12:
        end = date(start.year, 12, 31)
    else:
        end = date(start.year, start.month + 1, 1) - timedelta(days=1)
    return start, end


def scope_conditions(month: date) -> tuple[ColumnElement[bool], ...]:
    """SQL conditions selecting employees in scope for one payroll month."""
    start, end = month_bounds(month)
    return (
        col(Employee.hire_date) <= end,
        (col(Employee.resign_date).is_(None)) | (col(Employee.resign_date) >= start),
    )


def employee_in_scope(employee: Employee, month: date) -> bool:
    """Derive scope from hire/resign dates; company is checked by the caller."""
    start, end = month_bounds(month)
    if employee.hire_date > end:
        return False
    return employee.resign_date is None or employee.resign_date >= start


def scoped_employees(
    session: Session, *, company_id: uuid.UUID, month: date
) -> list[Employee]:
    """Return in-scope employees of one company, ordered by employee number."""
    return list(
        session.exec(
            select(Employee)
            .join(Department, col(Employee.dept_id) == col(Department.id))
            .where(
                col(Department.company_id) == company_id,
                *scope_conditions(month),
            )
            .order_by(col(Employee.employee_no).asc())
        ).all()
    )


def company_employees(session: Session, *, company_id: uuid.UUID) -> list[Employee]:
    """Return every employee whose department belongs to the company."""
    return list(
        session.exec(
            select(Employee)
            .join(Department, col(Employee.dept_id) == col(Department.id))
            .where(col(Department.company_id) == company_id)
            .order_by(col(Employee.employee_no).asc())
        ).all()
    )


def is_active_status(employee: Employee) -> bool:
    return employee.status in (
        EmployeeStatus.ACTIVE,
        EmployeeStatus.PROBATION,
    )
