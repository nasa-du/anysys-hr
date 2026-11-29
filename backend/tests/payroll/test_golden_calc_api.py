"""Golden cases through the public calculate endpoint.

The pure kernel and the database adapter already cover cases 01, 03, 08. These
API smokes prove the month route preserves the same values and failure
envelope through the HTTP boundary (spec 18.5 and 20).
"""

from datetime import date
from decimal import Decimal

from fastapi.testclient import TestClient
from sqlmodel import Session, col, select

from app.core.config import settings
from app.enums import SalaryFieldCalcMode, SalaryFieldCategory
from app.models import (
    CalcSchemeFormula,
    PayrollResult,
    PayrollResultValue,
    SalaryFieldDef,
)
from tests.payroll.calc_fixtures import (
    add_monthly_inputs,
    create_config_bundle,
    create_scope_employee,
    ensure_payroll_month,
    lock_attendance,
)
from tests.payroll.golden_fixtures import GOLDEN_DIR, load_json

MONTH = date(2026, 9, 1)
MONTH_LABEL = "2026-09"
API = f"{settings.API_V1_STR}/payroll"


def _case(name: str) -> dict:
    return load_json(GOLDEN_DIR / "cases" / f"{name}.json")


def _calculate(
    client: TestClient, headers: dict[str, str], company_id
) -> tuple[int, dict]:
    response = client.post(
        f"{API}/months/{MONTH_LABEL}/calculate",
        headers=headers,
        params={"company_id": str(company_id)},
    )
    return response.status_code, response.json()


def _values(db: Session, company_id) -> dict[str, Decimal]:
    result = db.exec(
        select(PayrollResult).where(col(PayrollResult.company_id) == company_id)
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


def test_case_01_default_formulas_via_calculate_api(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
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

    status, body = _calculate(client, superuser_token_headers, bundle.company.id)

    assert status == 200, body
    assert body["trigger"] == "initial"
    assert body["status"] == "succeeded"
    values = _values(db, bundle.company.id)
    for field_key, expected in case["expected"]["values"].items():
        assert values[field_key] == Decimal(expected), field_key


def test_case_03_custom_fields_via_calculate_api(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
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

    status, body = _calculate(client, superuser_token_headers, bundle.company.id)

    assert status == 200, body
    values = _values(db, bundle.company.id)
    for field_key, expected in case["expected"]["values"].items():
        assert values[field_key] == Decimal(expected), field_key


def test_case_08_consistency_violations_via_calculate_api(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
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

    status, body = _calculate(client, superuser_token_headers, bundle.company.id)

    assert status == 409, body
    detail = body["detail"]
    assert detail["code"] == "formula_consistency_failed"
    assert detail["calc_run_id"] is not None
    actual = [
        {
            "check": violation["check"],
            "expected": violation["expected"],
            "actual": violation["actual"],
        }
        for violation in detail["violations"]
    ]
    assert actual == case["expected"]["consistency"]

    run = client.get(
        f"{API}/calc-runs/{detail['calc_run_id']}",
        headers=superuser_token_headers,
        params={"company_id": str(bundle.company.id)},
    )
    assert run.status_code == 200, run.text
    assert run.json()["error_code"] == "formula_consistency_failed"
    persisted = run.json()["summary"]
    assert persisted["violation_count"] == len(actual)
    assert [
        {
            "check": violation["check"],
            "expected": violation["expected"],
            "actual": violation["actual"],
        }
        for violation in persisted["violations"]
    ] == actual
