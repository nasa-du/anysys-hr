"""Attendance import template workbooks (help module H2).

Headers come from the parser's canonical field registry so a downloaded
workbook maps automatically in the import wizard. The sample variant adds three
placeholder rows dated inside the current Asia/Shanghai month; it never matches
real employees and is meant to be replaced before upload.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime
from zoneinfo import ZoneInfo

from app.enums import ImportDataType, ImportTemplateVariant
from app.services.attendance.import_mapping import TEMPLATE_FIELDS, template_headers
from app.services.importing.template import render_import_template

SHANGHAI = ZoneInfo("Asia/Shanghai")
SAMPLE_COMMENT = "示例数据仅演示格式，上传前替换为本公司员工"
SAMPLE_DEPARTMENT = "示例部门"
APPROVED = "审批通过"
PLACEHOLDER_EMPLOYEES: tuple[tuple[str, str], ...] = (
    ("DEMO001", "示例员工一"),
    ("DEMO002", "示例员工二"),
    ("DEMO003", "示例员工三"),
)
PUNCH_TIMES = ("08:18", "17:32", "08:18")

SAMPLE_ROWS = Callable[[date], list[dict[str, str]]]


@dataclass(frozen=True)
class AttendanceTemplateSpec:
    sheet_title: str
    file_stem: str
    sample_rows: SAMPLE_ROWS


def shanghai_today() -> date:
    """The download-time calendar date in Asia/Shanghai."""
    return datetime.now(SHANGHAI).date()


def _iso_day(today: date, day_number: int) -> str:
    return today.replace(day=day_number).isoformat()


def _placeholder_rows() -> list[dict[str, str]]:
    return [
        {"employee_name": name, "department_raw": SAMPLE_DEPARTMENT}
        for _, name in PLACEHOLDER_EMPLOYEES
    ]


def _punch_samples(today: date) -> list[dict[str, str]]:
    rows = _placeholder_rows()
    day = _iso_day(today, 1)
    for row, (employee_no, _), punch_time in zip(
        rows, PLACEHOLDER_EMPLOYEES, PUNCH_TIMES, strict=True
    ):
        row.update(
            {
                "employee_no": employee_no,
                "attendance_date": day,
                "punch_time": f"{day} {punch_time}",
                "punch_result": "正常",
            }
        )
    return rows


def _trip_samples(today: date) -> list[dict[str, str]]:
    day = _iso_day(today, 2)
    rows = _placeholder_rows()
    for row in rows:
        row.update(
            {
                "start_at": f"{day} 08:00",
                "end_at": f"{day} 12:00",
                "days_declared": "0.5",
                "reason": "示例出差",
                "approval_result": APPROVED,
            }
        )
    return rows


def _ot_samples(today: date) -> list[dict[str, str]]:
    day = _iso_day(today, 3)
    rows = _placeholder_rows()
    for row in rows:
        row.update(
            {
                "start_at": f"{day} 18:00",
                "end_at": f"{day} 20:00",
                "declared_raw": "2",
                "reason": "示例加班",
                "approval_result": APPROVED,
            }
        )
    return rows


def _leave_samples(today: date) -> list[dict[str, str]]:
    day = _iso_day(today, 3)
    rows = _placeholder_rows()
    for row in rows:
        row.update(
            {
                "leave_type_raw": "事假",
                "days": "1",
                "rest_start_at": f"{day} 08:30",
                "rest_end_at": f"{day} 17:30",
                "reason": "示例请假",
                "approval_result": APPROVED,
            }
        )
    return rows


TEMPLATE_SPECS: dict[ImportDataType, AttendanceTemplateSpec] = {
    ImportDataType.PUNCH: AttendanceTemplateSpec(
        "打卡", "打卡导入模板", _punch_samples
    ),
    ImportDataType.TRIP: AttendanceTemplateSpec(
        "出差", "外出-出差导入模板", _trip_samples
    ),
    ImportDataType.OT: AttendanceTemplateSpec("加班", "加班单导入模板", _ot_samples),
    ImportDataType.LEAVE: AttendanceTemplateSpec(
        "请假", "请假-补休导入模板", _leave_samples
    ),
}

VARIANT_LABELS: dict[ImportTemplateVariant, str] = {
    ImportTemplateVariant.BLANK: "空白",
    ImportTemplateVariant.SAMPLE: "示例数据",
}


@dataclass(frozen=True)
class AttendanceTemplate:
    content: bytes
    filename: str
    ascii_filename: str


def build_attendance_template(
    *,
    data_type: ImportDataType,
    variant: ImportTemplateVariant,
) -> AttendanceTemplate:
    """Build one attendance template workbook for the requested variant."""
    spec = TEMPLATE_SPECS[data_type]
    variant_label = VARIANT_LABELS[variant]
    filename = f"{spec.file_stem}-{variant_label}.xlsx"
    rows: list[list[str]] = []
    header_comment: str | None = None
    if variant is ImportTemplateVariant.SAMPLE:
        fields = TEMPLATE_FIELDS[data_type]
        rows = [
            [values.get(field, "") for field in fields]
            for values in spec.sample_rows(shanghai_today())
        ]
        header_comment = SAMPLE_COMMENT
    content = render_import_template(
        sheet_title=spec.sheet_title,
        headers=template_headers(data_type),
        rows=rows,
        header_comment=header_comment,
    )
    return AttendanceTemplate(
        content=content,
        filename=filename,
        ascii_filename=f"attendance-{data_type.value}-template-{variant.value}.xlsx",
    )
