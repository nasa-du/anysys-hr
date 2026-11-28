"""Formula catalog, validate, and trial endpoints.

These tests exercise the HTTP contract end to end, including employee+month
resolution against real salary composition, attendance, and monthly input
rows, and the guarantee that trial and validate write nothing.
"""

import time
import uuid
from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, delete, select

from app.core.config import settings
from app.enums import (
    AttendanceMonthStatus,
    CalcRunStatus,
    CalcRunTrigger,
    PayrollInputSource,
    SalaryFieldCalcMode,
    SalaryFieldCategory,
)
from app.models import (
    AttendanceMonth,
    CalcScheme,
    CalcSchemeFormula,
    CompensationComposition,
    CompensationCompositionVersion,
    Employee,
    PayrollCalcRun,
    PayrollConfigRevision,
    PayrollInputValue,
    PayrollMonth,
    PayrollMonthInput,
    PayrollResult,
    PositionPayrollConfig,
    SalaryFieldDef,
    User,
    WorkdayParam,
)
from app.services.payroll.errors import FormulaErrorCode
from app.services.payroll.formula import FormulaError
from app.services.payroll.formulas import BATCH_WALL_CLOCK_SECONDS, BatchDeadline
from tests.utils.attendance_factories import (
    create_attendance_month,
    create_attendance_month_summary,
    create_calc_run,
    create_month_snapshot,
)
from tests.utils.factories import (
    create_company,
    create_department,
    create_employee,
    create_position,
)

FORMULAS = "/api/v1/payroll/formulas"
MONTH = date(2026, 9, 1)

PAYROLL_INPUTS = {
    "phone_allowance": Decimal("100.00"),
    "car_allowance": Decimal("200.00"),
    "other_addon": Decimal("0.00"),
    "production_bonus": Decimal("500.00"),
    "commission": Decimal("1000.00"),
    "admin_deduct": Decimal("-100.00"),
    "social_this": Decimal("-800.00"),
    "tax": Decimal("-300.00"),
    "paid_advance": Decimal("-1000.00"),
}


def _superuser(db: Session) -> User:
    return db.exec(select(User).where(User.email == settings.FIRST_SUPERUSER)).one()


def _create_scheme(db: Session, company_id: uuid.UUID) -> CalcScheme:
    scheme = CalcScheme(
        company_id=company_id, calc_code="STD", calc_name="标准计算方案"
    )
    db.add(scheme)
    db.commit()
    db.refresh(scheme)
    return scheme


def _create_full_employee_setup(db: Session) -> dict[str, object]:
    company = create_company(db)
    department = create_department(db, company=company)
    position = create_position(db, company=company, dept=department)
    employee = create_employee(
        db, dept=department, position=position, employee_no="E101", name="张三"
    )

    composition = CompensationComposition(
        company_id=company.id, comp_code="STD", comp_name="标准薪资构成"
    )
    db.add(composition)
    db.commit()
    db.refresh(composition)
    version = CompensationCompositionVersion(
        comp_id=composition.id,
        version_no=1,
        base_salary=Decimal("10000.00"),
        hightemp_subsidy=Decimal("300.00"),
        performance_salary=Decimal("2000.00"),
        overtime_pay=Decimal("1000.00"),
        confidentiality_allowance=Decimal("500.00"),
        social_subsidy=Decimal("200.00"),
        noncompete_subsidy=Decimal("0.00"),
        total_package=Decimal("14000.00"),
    )
    scheme = _create_scheme(db, company.id)
    workday = WorkdayParam(
        company_id=company.id,
        workday_code="STD",
        workday_name="标准工时",
        avg_pay_days=Decimal("21.75"),
        work_hours=Decimal("8.00"),
        ot_mult_weekday=Decimal("1.50"),
        ot_mult_weekend=Decimal("2.00"),
        ot_mult_holiday=Decimal("3.00"),
        min_wage=Decimal("2040.00"),
    )
    db.add(version)
    db.add(workday)
    db.commit()
    db.refresh(workday)
    assembly = PositionPayrollConfig(
        position_id=position.id,
        comp_id=composition.id,
        calc_scheme_id=scheme.id,
        workday_param_id=workday.id,
    )
    db.add(assembly)
    db.commit()

    attendance_month = create_attendance_month(
        db,
        company_id=company.id,
        month=MONTH,
        status=AttendanceMonthStatus.LOCKED,
        is_stale=False,
        locked_at=datetime.now(UTC),
    )
    calc_run = create_calc_run(
        db,
        attendance_month_id=attendance_month.id,
        trigger=CalcRunTrigger.MANUAL,
        status=CalcRunStatus.SUCCESS,
    )
    snapshot = create_month_snapshot(
        db,
        attendance_month_id=attendance_month.id,
        calc_run_id=calc_run.id,
        locked_by=_superuser(db).id,
        company_id=company.id,
        month=MONTH,
    )
    create_attendance_month_summary(
        db,
        company_id=company.id,
        attendance_month_id=attendance_month.id,
        calc_run_id=calc_run.id,
        employee_id=employee.id,
        weekday_full=Decimal("21.0"),
        weekend_full=Decimal("9.0"),
        weekday_attended=Decimal("20.0"),
        weekend_attended=Decimal("8.0"),
        paid_leave_days=Decimal("1.0"),
        ot_weekday_hours=Decimal("10.00"),
        ot_weekend_hours=Decimal("6.00"),
        ot_holiday_hours=Decimal("0.00"),
        attendance_deduct=Decimal("-50.00"),
    )

    payroll_month = PayrollMonth(company_id=company.id, month=MONTH)
    db.add(payroll_month)
    db.commit()
    db.refresh(payroll_month)
    month_input = PayrollMonthInput(
        payroll_month_id=payroll_month.id, employee_id=employee.id
    )
    db.add(month_input)
    db.commit()
    db.refresh(month_input)
    field_defs = {
        field.field_key: field
        for field in db.exec(
            select(SalaryFieldDef).where(SalaryFieldDef.field_key.in_(PAYROLL_INPUTS))
        ).all()
    }
    for field_key, value in PAYROLL_INPUTS.items():
        db.add(
            PayrollInputValue(
                input_id=month_input.id,
                field_def_id=field_defs[field_key].id,
                value=value,
                source=PayrollInputSource.IMPORT,
                updated_at=datetime.now(UTC),
            )
        )
    db.commit()

    return {
        "company": company,
        "employee": employee,
        "position": position,
        "scheme": scheme,
        "attendance_snapshot": snapshot,
        "attendance_calc_run": calc_run,
    }


def test_formula_endpoints_require_login(client: TestClient) -> None:
    company_id = uuid.uuid4()

    assert (
        client.get(
            f"{FORMULAS}/catalog", params={"company_id": str(company_id)}
        ).status_code
        == 401
    )
    assert (
        client.post(
            f"{FORMULAS}/validate",
            json={"field_key": "net", "formula": "gross"},
        ).status_code
        == 401
    )
    assert (
        client.post(
            f"{FORMULAS}/trial",
            json={
                "company_id": str(company_id),
                "month": "2026-09",
            },
        ).status_code
        == 401
    )


def test_catalog_returns_fields_functions_and_numeric_parameters(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    company = create_company(db)

    response = client.get(
        f"{FORMULAS}/catalog",
        params={"company_id": str(company.id)},
        headers=superuser_token_headers,
    )

    assert response.status_code == 200
    body = response.json()
    assert body["engine_version"] == "1.0.0"
    assert {function["name"] for function in body["functions"]} == {
        "IF",
        "ROUND",
        "SUM",
        "MIN",
        "MAX",
        "ABS",
    }
    assert len(body["fields"]) == 32
    fields = {field["field_key"]: field for field in body["fields"]}
    assert fields["base_pay"]["format"] == "money"
    assert fields["base_pay"]["default_formula"].startswith("ROUND(")
    assert fields["weekday_full"]["format"] == "days"
    assert fields["ot_weekday_hours"]["format"] == "hours"
    parameter_keys = {param["key"] for param in body["numeric_parameters"]}
    assert {
        "avg_pay_days",
        "work_hours",
        "ot_mult_weekday",
        "ot_mult_weekend",
        "ot_mult_holiday",
        "min_wage",
        "tax_threshold",
        "tax_rate",
        "social_rate",
    } <= parameter_keys
    kinds = {param["key"]: param["kind"] for param in body["numeric_parameters"]}
    assert kinds["tax_threshold"] == "global"
    assert kinds["avg_pay_days"] == "workday"


def test_catalog_includes_custom_fixed_field_metadata(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    company = create_company(db)
    db.add(
        SalaryFieldDef(
            field_key="meal_allowance",
            label="餐补",
            category=SalaryFieldCategory.ADDON,
            calc_mode=SalaryFieldCalcMode.FIXED,
            fixed_value=Decimal("200.00"),
            display_order=1_000,
        )
    )
    db.commit()

    response = client.get(
        f"{FORMULAS}/catalog",
        params={"company_id": str(company.id)},
        headers=superuser_token_headers,
    )

    assert response.status_code == 200
    fields = {field["field_key"]: field for field in response.json()["fields"]}
    assert fields["meal_allowance"]["fixed_value"] == "200.00"
    assert fields["meal_allowance"]["format"] == "money"
    assert fields["meal_allowance"]["is_system"] is False


def test_catalog_missing_company_is_404(
    client: TestClient, superuser_token_headers: dict[str, str]
) -> None:
    response = client.get(
        f"{FORMULAS}/catalog",
        params={"company_id": str(uuid.uuid4())},
        headers=superuser_token_headers,
    )

    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "not_found"


def test_validate_returns_normalized_formula_dependencies_and_order(
    client: TestClient, superuser_token_headers: dict[str, str]
) -> None:
    response = client.post(
        f"{FORMULAS}/validate",
        json={"field_key": "net", "formula": "=ROUND(gross + deduct_sum, 2)"},
        headers=superuser_token_headers,
    )

    assert response.status_code == 200
    body = response.json()
    assert body["valid"] is True
    assert body["normalized_formula"] == "ROUND(gross + deduct_sum, 2)"
    assert body["dependencies"] == ["gross", "deduct_sum"]
    assert body["formula_errors"] == []
    assert body["topological_order"].index("base_pay") < body[
        "topological_order"
    ].index("net")


def test_validate_reports_syntax_errors_with_chinese_message_and_position(
    client: TestClient, superuser_token_headers: dict[str, str]
) -> None:
    response = client.post(
        f"{FORMULAS}/validate",
        json={"field_key": "net", "formula": "gross +"},
        headers=superuser_token_headers,
    )

    assert response.status_code == 200
    body = response.json()
    assert body["valid"] is False
    error = body["formula_errors"][0]
    assert error["code"] == "formula_syntax_error"
    assert error["field_key"] == "net"
    assert error["position"] == 7
    assert any("一" <= char <= "鿿" for char in error["message"])


def test_validate_detects_cycles_against_scheme_overrides(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    company = create_company(db)
    scheme = _create_scheme(db, company.id)
    fields = {
        field.field_key: field
        for field in db.exec(
            select(SalaryFieldDef).where(
                SalaryFieldDef.field_key.in_(
                    ["base_pay", "performance", "overtime_pay_actual"]
                )
            )
        ).all()
    }
    overrides = {
        "base_pay": "performance + 1",
        "performance": "overtime_pay_actual + 1",
        "overtime_pay_actual": "base_pay + 1",
    }
    for field_key, formula in overrides.items():
        db.add(
            CalcSchemeFormula(
                calc_scheme_id=scheme.id,
                field_def_id=fields[field_key].id,
                formula_expr=formula,
            )
        )
    db.commit()

    response = client.post(
        f"{FORMULAS}/validate",
        json={
            "field_key": "base_pay",
            "formula": "performance + 1",
            "calc_scheme_id": str(scheme.id),
        },
        headers=superuser_token_headers,
    )

    assert response.status_code == 200
    body = response.json()
    assert body["valid"] is False
    error = body["formula_errors"][0]
    assert error["code"] == "formula_cycle"
    assert error["field_key"] == "base_pay"
    assert error["params"]["path"] == (
        "base_pay -> performance -> overtime_pay_actual -> base_pay"
    )


def test_validate_reports_unknown_references_and_limits(
    client: TestClient, superuser_token_headers: dict[str, str]
) -> None:
    unknown = client.post(
        f"{FORMULAS}/validate",
        json={"field_key": "net", "formula": "not_a_field + 1"},
        headers=superuser_token_headers,
    ).json()
    assert unknown["valid"] is False
    assert unknown["formula_errors"][0]["code"] == "formula_unknown_field"

    arity = client.post(
        f"{FORMULAS}/validate",
        json={"field_key": "net", "formula": "ROUND(1)"},
        headers=superuser_token_headers,
    ).json()
    assert arity["valid"] is False
    assert arity["formula_errors"][0]["code"] == "formula_arity_error"

    overlong = client.post(
        f"{FORMULAS}/validate",
        json={"field_key": "net", "formula": "1" * 2_001},
        headers=superuser_token_headers,
    ).json()
    assert overlong["valid"] is False
    assert overlong["formula_errors"][0]["code"] == "formula_limit_exceeded"


def test_validate_is_side_effect_free(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    company = create_company(db)
    scheme = _create_scheme(db, company.id)
    revisions_before = len(db.exec(select(PayrollConfigRevision)).all())
    formulas_before = len(db.exec(select(CalcSchemeFormula)).all())

    response = client.post(
        f"{FORMULAS}/validate",
        json={
            "field_key": "gross",
            "formula": "ROUND(normal_pay + addon_sum, 2)",
            "calc_scheme_id": str(scheme.id),
        },
        headers=superuser_token_headers,
    )

    assert response.status_code == 200
    assert response.json()["valid"] is True
    assert len(db.exec(select(PayrollConfigRevision)).all()) == revisions_before
    assert len(db.exec(select(CalcSchemeFormula)).all()) == formulas_before


def test_synthetic_trial_uses_the_labeled_sample_and_writes_nothing(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    company = create_company(db)
    results_before = len(db.exec(select(PayrollResult)).all())
    runs_before = len(db.exec(select(PayrollCalcRun)).all())
    inputs_before = len(db.exec(select(PayrollInputValue)).all())

    response = client.post(
        f"{FORMULAS}/trial",
        json={"company_id": str(company.id), "month": "2026-11"},
        headers=superuser_token_headers,
    )

    assert response.status_code == 200
    body = response.json()
    assert body["mode"] == "synthetic"
    assert body["sample_label"] == "合成样例"
    assert body["attendance_source"] is None
    fields = {field["field_key"]: field for field in body["fields"]}
    assert fields["base_pay"]["value"] == "5000.00"
    assert fields["base_pay"]["source"] == "formula"
    assert fields["base_pay"]["formula"].startswith("ROUND(")
    assert fields["normal_pay"]["value"] == "6500.00"
    assert fields["net"]["value"] == "6500.00"
    assert len(db.exec(select(PayrollResult)).all()) == results_before
    assert len(db.exec(select(PayrollCalcRun)).all()) == runs_before
    assert len(db.exec(select(PayrollInputValue)).all()) == inputs_before


def test_trial_applies_a_draft_formula_without_writing(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    company = create_company(db)

    response = client.post(
        f"{FORMULAS}/trial",
        json={
            "company_id": str(company.id),
            "month": "2026-11",
            "field_key": "net",
            "formula": "gross + 100",
        },
        headers=superuser_token_headers,
    )

    assert response.status_code == 200
    body = response.json()
    fields = {field["field_key"]: field for field in body["fields"]}
    assert fields["net"]["value"] == "6600.00"
    assert fields["net"]["formula"] == "gross + 100"
    assert body["formula_errors"] == []
    assert body["violations"] == [
        {"check": "net", "expected": "6500.00", "actual": "6600.00"}
    ]


def test_trial_returns_formula_errors_with_keys_and_positions(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    company = create_company(db)

    response = client.post(
        f"{FORMULAS}/trial",
        json={
            "company_id": str(company.id),
            "month": "2026-11",
            "field_key": "net",
            "formula": "1 / 0",
        },
        headers=superuser_token_headers,
    )

    assert response.status_code == 200
    body = response.json()
    fields = {field["field_key"]: field for field in body["fields"]}
    assert fields["base_pay"]["value"] == "5000.00"
    assert "net" not in fields
    error = body["formula_errors"][0]
    assert error["code"] == "formula_division_by_zero"
    assert error["field_key"] == "net"
    assert error["position"] == 2
    assert "除数" in error["message"]


def test_batch_deadline_is_sixty_seconds_and_expires() -> None:
    assert BATCH_WALL_CLOCK_SECONDS == 60.0

    with pytest.raises(FormulaError) as raised:
        BatchDeadline(started_at=time.monotonic() - 61).check()

    assert raised.value.code is FormulaErrorCode.LIMIT_EXCEEDED
    assert "60" in raised.value.message


def test_employee_trial_resolves_composition_attendance_and_inputs(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    setup = _create_full_employee_setup(db)
    company = setup["company"]
    employee = setup["employee"]
    snapshot = setup["attendance_snapshot"]
    results_before = len(db.exec(select(PayrollResult)).all())
    inputs_before = len(db.exec(select(PayrollInputValue)).all())

    response = client.post(
        f"{FORMULAS}/trial",
        json={
            "company_id": str(company.id),
            "month": "2026-09",
            "employee_id": str(employee.id),
        },
        headers=superuser_token_headers,
    )

    assert response.status_code == 200
    body = response.json()
    assert body["mode"] == "employee"
    assert body["sample_label"] is None
    fields = {field["field_key"]: field for field in body["fields"]}
    assert fields["base_pay"]["value"] == "9523.81"
    assert fields["base_pay"]["source"] == "formula"
    assert fields["phone_allowance"]["value"] == "100.00"
    assert fields["phone_allowance"]["source"] == "import"
    assert fields["net"]["value"] == "14628.16"
    source = body["attendance_source"]
    assert source["schema_version"] == 1
    assert source["attendance_snapshot_id"] == str(snapshot.id)
    assert source["values"]["weekday_full"] == "21.0"
    assert source["values"]["attendance_deduct"] == "-50.00"
    assert len(db.exec(select(PayrollResult)).all()) == results_before
    assert len(db.exec(select(PayrollInputValue)).all()) == inputs_before


def test_employee_trial_materializes_absent_monthly_inputs_as_zero(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    setup = _create_full_employee_setup(db)
    company = setup["company"]
    employee = setup["employee"]
    db.exec(delete(PayrollInputValue))
    db.exec(delete(PayrollMonthInput))
    db.exec(delete(PayrollMonth))
    db.commit()

    response = client.post(
        f"{FORMULAS}/trial",
        json={
            "company_id": str(company.id),
            "month": "2026-09",
            "employee_id": str(employee.id),
        },
        headers=superuser_token_headers,
    )

    assert response.status_code == 200
    body = response.json()
    fields = {field["field_key"]: field for field in body["fields"]}
    assert fields["phone_allowance"]["value"] == "0.00"
    assert fields["admin_deduct"]["value"] == "0.00"
    assert fields["addon_sum"]["value"] == "1961.49"
    assert fields["net"]["value"] == "15028.16"
    assert body["formula_errors"] == []


def test_employee_trial_without_assembly_is_blocked(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    company = create_company(db)
    department = create_department(db, company=company)
    position = create_position(db, company=company)
    employee = create_employee(db, dept=department, position=position)

    response = client.post(
        f"{FORMULAS}/trial",
        json={
            "company_id": str(company.id),
            "month": "2026-09",
            "employee_id": str(employee.id),
        },
        headers=superuser_token_headers,
    )

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "position_unconfigured"


def test_employee_trial_requires_locked_attendance(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    setup = _create_full_employee_setup(db)
    company = setup["company"]
    employee = setup["employee"]
    month = db.exec(select(AttendanceMonth)).one()
    month.status = AttendanceMonthStatus.DRAFT
    db.add(month)
    db.commit()

    response = client.post(
        f"{FORMULAS}/trial",
        json={
            "company_id": str(company.id),
            "month": "2026-09",
            "employee_id": str(employee.id),
        },
        headers=superuser_token_headers,
    )

    assert response.status_code == 409
    assert response.json()["detail"]["code"] == "attendance_month_not_locked"


def test_employee_trial_cross_company_employee_is_not_found(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    setup = _create_full_employee_setup(db)
    other_company = create_company(db)
    employee: Employee = setup["employee"]

    response = client.post(
        f"{FORMULAS}/trial",
        json={
            "company_id": str(other_company.id),
            "month": "2026-09",
            "employee_id": str(employee.id),
        },
        headers=superuser_token_headers,
    )

    assert response.status_code == 404
    assert response.json()["detail"]["code"] == "not_found"


@pytest.mark.parametrize(
    "payload",
    [
        {"month": "2026-09"},
        {"company_id": "not-a-uuid", "month": "2026-09"},
        {"company_id": str(uuid.uuid4()), "month": "2026-13"},
        {"month": "2026-09", "formula": "1 + 1"},
    ],
)
def test_trial_request_shape_is_validated(
    client: TestClient,
    superuser_token_headers: dict[str, str],
    payload: dict[str, object],
) -> None:
    response = client.post(
        f"{FORMULAS}/trial", json=payload, headers=superuser_token_headers
    )

    assert response.status_code == 422
