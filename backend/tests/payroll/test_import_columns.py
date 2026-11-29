"""Payroll import vocabulary: header mapping, numbers, and employee scope.

Seam: ``app.services.payroll.import_columns``. These are the pure rules the
preview and manual input share, exercised without HTTP.
"""

from datetime import date
from decimal import Decimal

import pytest
from sqlmodel import Session

from app.core.errors import DomainError
from app.enums import EmployeeStatus, SalaryFieldCategory
from app.services.importing.errors import ImportErrorCode
from app.services.importing.parsing import SourceRow
from app.services.payroll import import_columns
from app.services.payroll.errors import ImportRowErrorCode, PayrollErrorCode
from tests.utils.factories import (
    create_company,
    create_department,
    create_employee,
    create_position,
)


def _row(number: int, *cells: str) -> SourceRow:
    return SourceRow(row_number=number, cells=list(cells))


def _registry(db: Session) -> import_columns.ColumnRegistry:
    return import_columns.build_registry(db)


def test_amount_parsing_accepts_spec_7_10_forms() -> None:
    addon = SalaryFieldCategory.ADDON
    assert import_columns.parse_amount("", category=addon).value == Decimal("0.00")
    assert import_columns.parse_amount("  ", category=addon).value == Decimal("0.00")
    assert import_columns.parse_amount("100", category=addon).value == Decimal("100.00")
    assert import_columns.parse_amount("¥1,234.50", category=addon).value == (
        Decimal("1234.50")
    )
    assert import_columns.parse_amount("￥1,234.50", category=addon).value == (
        Decimal("1234.50")
    )
    assert import_columns.parse_amount("１２３", category=addon).value == Decimal(
        "123.00"
    )
    assert import_columns.parse_amount("+100.20", category=addon).value == Decimal(
        "100.20"
    )
    assert import_columns.parse_amount("-100.20", category=addon).value == Decimal(
        "-100.20"
    )
    assert import_columns.parse_amount(".5", category=addon).value == Decimal("0.50")


def test_amount_parsing_rejects_bad_numbers_scale_and_range() -> None:
    addon = SalaryFieldCategory.ADDON
    for raw in ("abc", "1e5", "1.2.3", "--1", "12元"):
        with pytest.raises(import_columns.ImportValueError) as exc_info:
            import_columns.parse_amount(raw, category=addon)
        assert exc_info.value.code is ImportRowErrorCode.INVALID_NUMBER, raw

    with pytest.raises(import_columns.ImportValueError) as exc_info:
        import_columns.parse_amount("100.001", category=addon)
    assert exc_info.value.code is ImportRowErrorCode.IMPORT_VALUE_SCALE
    assert "两位小数" in exc_info.value.message

    with pytest.raises(import_columns.ImportValueError) as exc_info:
        import_columns.parse_amount("1000000000000", category=addon)
    assert exc_info.value.code is ImportRowErrorCode.INVALID_RANGE


def test_deduction_sign_is_normalized_with_a_warning() -> None:
    deduction = SalaryFieldCategory.DEDUCTION
    parsed = import_columns.parse_amount("735", category=deduction)
    assert parsed.value == Decimal("-735.00")
    assert parsed.warnings == (import_columns.ImportWarningCode.SIGN_NORMALIZED,)

    kept = import_columns.parse_amount("-735", category=deduction)
    assert kept.value == Decimal("-735.00")
    assert kept.warnings == ()

    zero = import_columns.parse_amount("0", category=deduction)
    assert zero.value == Decimal("0.00")
    assert zero.warnings == ()

    addon = import_columns.parse_amount("735", category=SalaryFieldCategory.ADDON)
    assert addon.value == Decimal("735.00")


def test_detection_maps_aliases_and_ignores_attendance_and_unknown_columns(
    db: Session,
) -> None:
    table = import_columns.detect_table(
        [
            _row(
                1,
                "工号",
                "姓名",
                "电话补贴",
                "本期社保",
                "工作日出勤",
                "绩效(实)",
                "备注",
            ),
            _row(2, "E001", "张三", "100", "-735", "20", "1000", "x"),
        ],
        _registry(db),
    )

    assert table.header_row_number == 1
    assert table.mapping_snapshot == {
        "employee_no": "工号",
        "employee_name": "姓名",
        "performance": "绩效(实)",
        "phone_allowance": "电话补贴",
        "social_this": "本期社保",
        "weekday_attended": "工作日出勤",
    }
    assert table.importable_fields == (
        "phone_allowance",
        "social_this",
    )
    assert [(item.column, item.kind) for item in table.ignored_columns] == [
        ("工作日出勤", "attendance"),
        ("绩效(实)", "non_importable"),
        ("备注", "unknown"),
    ]


def test_detection_accepts_custom_import_fields_by_label(db: Session) -> None:
    from app.enums import SalaryFieldCalcMode
    from app.enums import SalaryFieldCategory as Category
    from app.models import SalaryFieldDef

    db.add(
        SalaryFieldDef(
            field_key="meal_allowance",
            label="餐补",
            category=Category.ADDON,
            calc_mode=SalaryFieldCalcMode.IMPORT,
            display_order=1000,
        )
    )
    db.commit()

    table = import_columns.detect_table(
        [_row(1, "工号", "餐补"), _row(2, "E001", "300")],
        _registry(db),
    )

    assert table.importable_fields == ("meal_allowance",)
    assert table.mapping["meal_allowance"].index == 1


def test_detection_fails_fatally_for_missing_key_duplicates_and_no_importable(
    db: Session,
) -> None:
    registry = _registry(db)

    with pytest.raises(DomainError) as exc_info:
        import_columns.detect_table(
            [_row(1, "姓名", "话费"), _row(2, "张三", "100")], registry
        )
    assert exc_info.value.code == ImportErrorCode.MISSING_REQUIRED_COLUMN

    with pytest.raises(DomainError) as exc_info:
        import_columns.detect_table(
            [_row(1, "工号", "工号", "话费"), _row(2, "E1", "E2", "100")],
            registry,
        )
    assert exc_info.value.code == PayrollErrorCode.DUPLICATE_COLUMN_MAPPING

    with pytest.raises(DomainError) as exc_info:
        import_columns.detect_table(
            [
                _row(1, "工号", "工作日出勤", "考勤扣款"),
                _row(2, "E1", "20", "-10"),
            ],
            registry,
        )
    assert exc_info.value.code == PayrollErrorCode.NO_IMPORTABLE_COLUMNS


def test_detection_applies_explicit_mapping_override(db: Session) -> None:
    table = import_columns.detect_table(
        [_row(1, "工号", "金额", "话费"), _row(2, "E1", "100", "5")],
        _registry(db),
        overrides={"phone_allowance": "金额"},
    )

    assert table.mapping_snapshot["phone_allowance"] == "金额"
    assert [item.column for item in table.ignored_columns] == ["话费"]

    with pytest.raises(DomainError) as exc_info:
        import_columns.detect_table(
            [_row(1, "工号", "话费"), _row(2, "E1", "5")],
            _registry(db),
            overrides={"phone_allowance": "不存在"},
        )
    assert exc_info.value.code == ImportErrorCode.MISSING_REQUIRED_COLUMN

    with pytest.raises(DomainError) as exc_info:
        import_columns.detect_table(
            [_row(1, "工号", "话费"), _row(2, "E1", "5")],
            _registry(db),
            overrides={"unknown_field": "话费"},
        )
    assert exc_info.value.code == ImportErrorCode.IMPORT_PARSE_FAILED


def test_scope_comes_from_hire_and_resign_dates_and_company(db: Session) -> None:
    company = create_company(db)
    other_company = create_company(db)
    department = create_department(db, company=company)
    other_department = create_department(db, company=other_company)
    position = create_position(db, company=company)
    other_position = create_position(db, company=other_company)

    in_scope = create_employee(
        db,
        dept=department,
        position=position,
        employee_no="E001",
        name="在职",
        hire_date=date(2026, 1, 1),
    )
    resigned_in_month = create_employee(
        db,
        dept=department,
        position=position,
        employee_no="E002",
        name="当月离职",
        hire_date=date(2026, 1, 1),
        status=EmployeeStatus.RESIGNED,
        resign_date=date(2026, 9, 15),
    )
    future_hire = create_employee(
        db,
        dept=department,
        position=position,
        employee_no="E003",
        name="未来入职",
        hire_date=date(2026, 10, 1),
    )
    resigned_before = create_employee(
        db,
        dept=department,
        position=position,
        employee_no="E004",
        name="上月离职",
        hire_date=date(2025, 1, 1),
        status=EmployeeStatus.RESIGNED,
        resign_date=date(2026, 8, 31),
    )
    other_employee = create_employee(
        db,
        dept=other_department,
        position=other_position,
        employee_no="E005",
        name="其他公司",
    )

    assert import_columns.month_bounds(date(2026, 9, 1)) == (
        date(2026, 9, 1),
        date(2026, 9, 30),
    )
    assert import_columns.month_bounds(date(2026, 2, 1))[1] == date(2026, 2, 28)
    assert import_columns.month_bounds(date(2024, 2, 1))[1] == date(2024, 2, 29)

    employees = import_columns.scoped_employees(
        db, company_id=company.id, month=date(2026, 9, 1)
    )

    assert [employee.id for employee in employees] == [
        in_scope.id,
        resigned_in_month.id,
    ]
    assert import_columns.employee_in_scope(in_scope, date(2026, 9, 1))
    assert not import_columns.employee_in_scope(future_hire, date(2026, 9, 1))
    assert not import_columns.employee_in_scope(resigned_before, date(2026, 9, 1))
    assert other_employee.id not in {employee.id for employee in employees}
