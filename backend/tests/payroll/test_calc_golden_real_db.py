"""Approved golden cases through the real database adapter.

The pure kernel test covers the fixture contract. These tests create the same
composition, monthly input, and locked attendance values in PostgreSQL and
assert the calculation runner reproduces case-01, case-03, and case-08.
"""

from datetime import date
from decimal import Decimal

import pytest
from sqlmodel import Session, col, select

from app.core.errors import DomainError
from app.enums import (
    PayrollResultSource,
    SalaryFieldCalcMode,
    SalaryFieldCategory,
)
from app.models import (
    CalcSchemeFormula,
    PayrollInputValue,
    PayrollMonth,
    PayrollMonthInput,
    PayrollResult,
    PayrollResultValue,
    SalaryFieldDef,
)
from app.services.payroll.calc import runner
from tests.payroll.calc_fixtures import (
    add_monthly_inputs,
    create_config_bundle,
    create_scope_employee,
    ensure_payroll_month,
    lock_attendance,
)
from tests.payroll.golden_fixtures import GOLDEN_DIR, load_json

MONTH = date(2026, 9, 1)


def _case(name: str) -> dict:
    return load_json(GOLDEN_DIR / "cases" / f"{name}.json")


def _values(db: Session, run) -> dict[str, Decimal]:
    result = db.exec(
        select(PayrollResult).where(
            col(PayrollResult.payroll_month_id) == run.payroll_month_id
        )
    ).one()
    rows = db.exec(
        select(PayrollResultValue, SalaryFieldDef)
        .join(
            SalaryFieldDef,
            col(PayrollResultValue.field_def_id) == col(SalaryFieldDef.id),
        )
        .where(col(PayrollResultValue.result_id) == result.id)
    ).all()
    return {field.field_key: value.value for value, field in rows}


def test_case_01_default_formulas_through_the_database(db: Session) -> None:
    case = _case("case-01-default-formulas")
    bundle = create_config_bundle(db)
    person = create_scope_employee(
        db, bundle, employee_no="E0001", hire_date=date(2025, 1, 1)
    )
    add_monthly_inputs(
        db, company_id=bundle.company.id, month=MONTH, employees=[person]
    )
    lock_attendance(db, company=bundle.company, month=MONTH, employees=[person])
    ensure_payroll_month(db, company_id=bundle.company.id, month=MONTH)

    run = runner.calculate_month(db, company_id=bundle.company.id, month=MONTH)

    values = _values(db, run)
    for field_key, expected in case["expected"]["values"].items():
        assert values[field_key] == Decimal(expected), field_key


def test_case_03_custom_fields_through_the_database(db: Session) -> None:
    case = _case("case-03-custom-fields")
    bundle = create_config_bundle(
        db,
        amounts={
            "base_salary": "5000.00",
            "hightemp_subsidy": "0.00",
            "performance_salary": "0.00",
            "overtime_pay": "0.00",
            "confidentiality_allowance": "0.00",
            "social_subsidy": "0.00",
            "noncompete_subsidy": "0.00",
        },
    )
    seniority = SalaryFieldDef(
        field_key="seniority_pay",
        label="司龄补贴",
        category=SalaryFieldCategory.EARNING,
        calc_mode=SalaryFieldCalcMode.FORMULA,
        default_formula="ROUND(100, 2)",
        display_order=1000,
    )
    night = SalaryFieldDef(
        field_key="night_shift_allowance",
        label="夜班津贴",
        category=SalaryFieldCategory.ADDON,
        calc_mode=SalaryFieldCalcMode.FORMULA,
        default_formula="ROUND(ot_weekday_hours * 5, 2)",
        display_order=1010,
    )
    db.add_all([seniority, night])
    db.commit()
    db.refresh(seniority)
    db.refresh(night)
    for field_key, formula in case["input"]["formula_overrides"].items():
        field = db.exec(
            select(SalaryFieldDef).where(col(SalaryFieldDef.field_key) == field_key)
        ).one()
        db.add(
            CalcSchemeFormula(
                calc_scheme_id=bundle.scheme.id,
                field_def_id=field.id,
                formula_expr=formula,
            )
        )
    db.commit()
    person = create_scope_employee(
        db, bundle, employee_no="E0001", hire_date=date(2025, 1, 1)
    )
    add_monthly_inputs(
        db,
        company_id=bundle.company.id,
        month=MONTH,
        employees=[person],
        values=dict.fromkeys(
            (
                "phone_allowance",
                "car_allowance",
                "other_addon",
                "production_bonus",
                "commission",
                "admin_deduct",
                "social_this",
                "tax",
                "paid_advance",
            ),
            "0.00",
        ),
    )
    lock_attendance(
        db,
        company=bundle.company,
        month=MONTH,
        employees=[person],
        values={
            "weekday_full": "21.0",
            "weekend_full": "9.0",
            "weekday_attended": "21.0",
            "weekend_attended": "9.0",
            "paid_leave_days": "0.0",
            "ot_weekday_hours": "10.00",
            "ot_weekend_hours": "0.00",
            "ot_holiday_hours": "0.00",
            "attendance_deduct": "0.00",
        },
    )
    ensure_payroll_month(db, company_id=bundle.company.id, month=MONTH)

    run = runner.calculate_month(db, company_id=bundle.company.id, month=MONTH)
    values = _values(db, run)

    for field_key, expected in case["expected"]["values"].items():
        assert values[field_key] == Decimal(expected), field_key


def test_case_08_consistency_violations_through_the_database(
    db: Session,
) -> None:
    case = _case("case-08-consistency-violations")
    bundle = create_config_bundle(
        db,
        amounts={
            "base_salary": "100.00",
            "hightemp_subsidy": "0.00",
            "performance_salary": "0.00",
            "overtime_pay": "0.00",
            "confidentiality_allowance": "0.00",
            "social_subsidy": "0.00",
            "noncompete_subsidy": "0.00",
        },
        overrides=case["input"]["formula_overrides"],
    )
    person = create_scope_employee(
        db, bundle, employee_no="E0001", hire_date=date(2025, 1, 1)
    )
    add_monthly_inputs(
        db,
        company_id=bundle.company.id,
        month=MONTH,
        employees=[person],
        values={
            "phone_allowance": "20.00",
            "car_allowance": "0.00",
            "other_addon": "0.00",
            "production_bonus": "0.00",
            "commission": "0.00",
            "admin_deduct": "0.00",
            "social_this": "-10.00",
            "tax": "0.00",
            "paid_advance": "0.00",
        },
    )
    lock_attendance(
        db,
        company=bundle.company,
        month=MONTH,
        employees=[person],
        values={
            "weekday_full": "1.0",
            "weekend_full": "1.0",
            "weekday_attended": "1.0",
            "weekend_attended": "1.0",
            "paid_leave_days": "0.0",
            "ot_weekday_hours": "0.00",
            "ot_weekend_hours": "0.00",
            "ot_holiday_hours": "0.00",
            "attendance_deduct": "0.00",
        },
    )
    ensure_payroll_month(db, company_id=bundle.company.id, month=MONTH)

    with pytest.raises(DomainError) as exc_info:
        runner.calculate_month(db, company_id=bundle.company.id, month=MONTH)

    assert exc_info.value.code == "formula_consistency_failed"
    actual = [
        {
            "check": violation.check,
            "expected": violation.expected,
            "actual": violation.actual,
        }
        for violation in exc_info.value.violations
    ]
    assert actual == case["expected"]["consistency"]


def test_case_10_sources_through_the_database(db: Session) -> None:
    case = _case("case-10-plan-import-fixed")
    bundle = create_config_bundle(
        db,
        amounts={
            "base_salary": "5000.00",
            "hightemp_subsidy": "100.00",
            "performance_salary": "0.00",
            "overtime_pay": "0.00",
            "confidentiality_allowance": "0.00",
            "social_subsidy": "0.00",
            "noncompete_subsidy": "0.00",
        },
    )
    meal = SalaryFieldDef(
        field_key="meal_allowance",
        label="餐补",
        category=SalaryFieldCategory.ADDON,
        calc_mode=SalaryFieldCalcMode.FIXED,
        fixed_value=Decimal("200.00"),
        display_order=1000,
    )
    bonus = SalaryFieldDef(
        field_key="special_bonus",
        label="专项奖",
        category=SalaryFieldCategory.ADDON,
        calc_mode=SalaryFieldCalcMode.IMPORT,
        source_key="special_bonus",
        display_order=1010,
    )
    db.add_all([meal, bonus])
    db.commit()
    field = db.exec(
        select(SalaryFieldDef).where(col(SalaryFieldDef.field_key) == "addon_sum")
    ).one()
    db.add(
        CalcSchemeFormula(
            calc_scheme_id=bundle.scheme.id,
            field_def_id=field.id,
            formula_expr=case["input"]["formula_overrides"]["addon_sum"],
        )
    )
    db.commit()
    person = create_scope_employee(
        db, bundle, employee_no="E0001", hire_date=date(2025, 1, 1)
    )
    add_monthly_inputs(
        db,
        company_id=bundle.company.id,
        month=MONTH,
        employees=[person],
        values=dict.fromkeys(
            (
                "phone_allowance",
                "car_allowance",
                "other_addon",
                "production_bonus",
                "commission",
                "admin_deduct",
                "social_this",
                "tax",
                "paid_advance",
                "special_bonus",
            ),
            "0.00",
        ),
    )
    lock_attendance(
        db,
        company=bundle.company,
        month=MONTH,
        employees=[person],
        values={
            "weekday_full": "21.0",
            "weekend_full": "9.0",
            "weekday_attended": "21.0",
            "weekend_attended": "9.0",
            "paid_leave_days": "0.0",
            "ot_weekday_hours": "0.00",
            "ot_weekend_hours": "0.00",
            "ot_holiday_hours": "0.00",
            "attendance_deduct": "0.00",
        },
    )
    ensure_payroll_month(db, company_id=bundle.company.id, month=MONTH)
    # Set the imported bonus to 300 for the only employee.
    month_row = db.exec(
        select(PayrollMonth).where(
            col(PayrollMonth.company_id) == bundle.company.id,
            col(PayrollMonth.month) == MONTH,
        )
    ).one()
    input_row = db.exec(
        select(PayrollMonthInput).where(
            col(PayrollMonthInput.payroll_month_id) == month_row.id
        )
    ).one()
    value_row = db.exec(
        select(PayrollInputValue).where(
            col(PayrollInputValue.input_id) == input_row.id,
            col(PayrollInputValue.field_def_id) == bonus.id,
        )
    ).one()
    value_row.value = Decimal("300.00")
    db.add(value_row)
    db.commit()

    run = runner.calculate_month(db, company_id=bundle.company.id, month=MONTH)
    values = _values(db, run)
    result = db.exec(
        select(PayrollResult).where(
            col(PayrollResult.payroll_month_id) == run.payroll_month_id
        )
    ).one()
    rows = db.exec(
        select(PayrollResultValue, SalaryFieldDef)
        .join(
            SalaryFieldDef,
            col(PayrollResultValue.field_def_id) == col(SalaryFieldDef.id),
        )
        .where(col(PayrollResultValue.result_id) == result.id)
    ).all()
    sources = {field.field_key: value.source for value, field in rows}
    assert values["hightemp"] == Decimal("100.00")
    assert values["meal_allowance"] == Decimal("200.00")
    assert values["special_bonus"] == Decimal("300.00")
    assert values["addon_sum"] == Decimal("500.00")
    assert sources["hightemp"] is PayrollResultSource.PLAN
    assert sources["meal_allowance"] is PayrollResultSource.FIXED
    assert sources["special_bonus"] is PayrollResultSource.IMPORT
    assert sources["base_pay"] is PayrollResultSource.FORMULA
