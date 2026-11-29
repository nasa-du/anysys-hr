"""Calculation runner and persistence over the real database.

Seam: ``app.services.payroll.calc.runner.calculate_month``. The tests drive
the full adapter path — configuration, scope, inputs, locked attendance,
kernel, run/result persistence — and assert the spec's atomicity, overwrite,
snapshot, and failure-retention rules (spec 8.3 to 8.5).
"""

from datetime import date
from decimal import Decimal

import pytest
from sqlmodel import Session, col, select

from app.core.errors import DomainError
from app.enums import (
    EmployeeStatus,
    PayrollCalcRunStatus,
    PayrollCalcRunTrigger,
    PayrollConfigEntityType,
    PayrollMonthStatus,
    PayrollResultSource,
    SalaryFieldCalcMode,
    SalaryFieldCategory,
)
from app.models import (
    AttendanceMonth,
    CalcRun,
    CalcSchemeFormula,
    PayrollCalcRun,
    PayrollMonth,
    PayrollResult,
    PayrollResultValue,
    SalaryFieldDef,
)
from app.services.payroll import config_staleness, month_state, revisions
from app.services.payroll.calc import context, runner
from app.services.payroll.common import current_payroll_month
from tests.payroll.calc_fixtures import (
    add_monthly_inputs,
    create_config_bundle,
    create_scope_employee,
    ensure_payroll_month,
    lock_attendance,
)
from tests.utils.attendance_factories import create_attendance_month_summary
from tests.utils.factories import create_position
from tests.utils.user import create_random_user

MONTH = date(2026, 9, 1)


def _db_setup(
    db: Session,
    *,
    employees: int = 1,
    overrides: dict[str, str] | None = None,
    amounts: dict[str, str] | None = None,
    month: date = MONTH,
) -> tuple[object, list, object]:
    bundle = create_config_bundle(db, overrides=overrides, amounts=amounts)
    people = [
        create_scope_employee(
            db,
            bundle,
            employee_no=f"E{index + 1:04d}",
            employee_name=f"员工{index + 1}",
            hire_date=date(2025, 1, 1),
        )
        for index in range(employees)
    ]
    add_monthly_inputs(db, company_id=bundle.company.id, month=month, employees=people)
    lock_attendance(db, company=bundle.company, month=month, employees=people)
    return (
        bundle,
        people,
        ensure_payroll_month(db, company_id=bundle.company.id, month=month),
    )


def _run(db: Session, bundle, month: date = MONTH, **kwargs) -> PayrollCalcRun:
    return runner.calculate_month(
        db, company_id=bundle.company.id, month=month, **kwargs
    )


def _result_for(db: Session, run: PayrollCalcRun, employee_id) -> PayrollResult:
    return db.exec(
        select(PayrollResult).where(
            col(PayrollResult.payroll_month_id) == run.payroll_month_id,
            col(PayrollResult.employee_id) == employee_id,
        )
    ).one()


def _values(db: Session, result: PayrollResult) -> dict[str, PayrollResultValue]:
    rows = db.exec(
        select(PayrollResultValue, SalaryFieldDef)
        .join(
            SalaryFieldDef,
            col(PayrollResultValue.field_def_id) == col(SalaryFieldDef.id),
        )
        .where(col(PayrollResultValue.result_id) == result.id)
    ).all()
    return {field.field_key: value for value, field in rows}


def test_successful_run_persists_results_values_and_snapshots(db: Session) -> None:
    bundle, people, month_row = _db_setup(db)

    run = _run(db, bundle)

    assert run.status is PayrollCalcRunStatus.SUCCEEDED
    assert run.trigger is PayrollCalcRunTrigger.INITIAL
    assert run.error_code is None
    assert run.summary is not None
    assert run.summary["employee_count"] == 1
    assert run.summary["result_count"] == 1
    assert run.summary["totals"]["net"] == "14628.16"
    assert run.config_snapshot["field_defs"]
    assert run.input_snapshot["employee_ids"] == [str(people[0].id)]
    assert run.input_version == month_row.input_version
    assert run.attendance_snapshot_version == 3
    assert run.calc_version == "attendance-calc-v1"
    assert run.rules_version == "rules-2026.09"

    db.refresh(month_row)
    assert month_row.status is PayrollMonthStatus.CALCULATED
    assert month_row.calculated_at is not None

    result = _result_for(db, run, people[0].id)
    assert result.calc_run_id == run.id
    assert result.position_code == bundle.position.position_code
    assert result.dept_path == [
        {
            "id": str(bundle.department.id),
            "code": bundle.department.dept_code,
            "name": bundle.department.dept_name,
        }
    ]
    assert result.attendance_source["values"]["attendance_deduct"] == "-50.00"
    values = _values(db, result)
    assert {key: values[key].value for key in result.attendance_source["values"]} == {
        key: Decimal(text) for key, text in result.attendance_source["values"].items()
    }
    assert len(values) == 32
    assert values["net"].value == Decimal("14628.16")
    assert values["base_pay"].source is PayrollResultSource.FORMULA
    assert values["phone_allowance"].source is PayrollResultSource.IMPORT
    assert values["weekday_full"].source is PayrollResultSource.IMPORT
    assert values["hightemp"].source is PayrollResultSource.PLAN
    assert all(value.produced_by_run_id == run.id for value in values.values())


def test_recalculation_overwrites_results_and_uses_manual_trigger(
    db: Session,
) -> None:
    bundle, people, _ = _db_setup(db)
    first = _run(db, bundle)
    first_result = _result_for(db, first, people[0].id)
    first_result_id = first_result.id

    second = _run(db, bundle)

    assert second.trigger is PayrollCalcRunTrigger.MANUAL
    result = _result_for(db, second, people[0].id)
    assert result.id == first_result_id
    assert result.calc_run_id == second.id
    assert (
        len(
            db.exec(
                select(PayrollResult).where(
                    col(PayrollResult.payroll_month_id) == second.payroll_month_id
                )
            ).all()
        )
        == 1
    )
    values = _values(db, result)
    assert all(value.produced_by_run_id == second.id for value in values.values())


def test_attendance_refresh_trigger_is_explicit(db: Session) -> None:
    bundle, _, _ = _db_setup(db)

    run = _run(db, bundle, refresh_attendance=True)

    assert run.trigger is PayrollCalcRunTrigger.ATTENDANCE_REFRESH


def test_attendance_failure_writes_a_failed_run_and_no_results(
    db: Session,
) -> None:
    bundle = create_config_bundle(db)
    person = create_scope_employee(
        db, bundle, employee_no="E0001", hire_date=date(2025, 1, 1)
    )
    add_monthly_inputs(
        db, company_id=bundle.company.id, month=MONTH, employees=[person]
    )
    month_row = ensure_payroll_month(db, company_id=bundle.company.id, month=MONTH)

    with pytest.raises(DomainError) as exc_info:
        _run(db, bundle)

    assert exc_info.value.code == "attendance_month_missing"
    run = db.exec(
        select(PayrollCalcRun).where(
            col(PayrollCalcRun.payroll_month_id) == month_row.id
        )
    ).one()
    assert run.status is PayrollCalcRunStatus.FAILED
    assert run.error_code == "attendance_month_missing"
    assert run.summary is not None
    assert (
        db.exec(
            select(PayrollResult).where(
                col(PayrollResult.payroll_month_id) == month_row.id
            )
        ).all()
        == []
    )
    db.refresh(month_row)
    assert month_row.status is PayrollMonthStatus.DRAFT


def test_missing_attendance_summary_lists_employees_in_the_failure(
    db: Session,
) -> None:
    bundle = create_config_bundle(db)
    people = [
        create_scope_employee(
            db,
            bundle,
            employee_no=f"E{index + 1:04d}",
            hire_date=date(2025, 1, 1),
        )
        for index in range(2)
    ]
    add_monthly_inputs(db, company_id=bundle.company.id, month=MONTH, employees=people)
    lock_attendance(db, company=bundle.company, month=MONTH, employees=[people[0]])

    with pytest.raises(DomainError) as exc_info:
        _run(db, bundle)

    error = exc_info.value
    assert error.code == "attendance_summary_missing"
    assert error.blocker_count == 1
    assert error.blockers is not None
    assert error.blockers[0].code == "E0002"


def test_formula_error_fails_the_run_and_keeps_prior_results(
    db: Session,
) -> None:
    month = current_payroll_month()
    bundle, people, _ = _db_setup(db, month=month)
    first = _run(db, bundle, month=month)
    prior_result = _result_for(db, first, people[0].id)
    prior_values = {
        key: (value.value, value.produced_by_run_id)
        for key, value in _values(db, prior_result).items()
    }

    field = db.exec(
        select(SalaryFieldDef).where(col(SalaryFieldDef.field_key) == "base_pay")
    ).one()
    db.add(
        CalcSchemeFormula(
            calc_scheme_id=bundle.scheme.id,
            field_def_id=field.id,
            formula_expr="1 / (weekday_full - weekday_full)",
        )
    )
    db.commit()

    with pytest.raises(DomainError) as exc_info:
        _run(db, bundle, month=month)

    error = exc_info.value
    assert error.code == "calc_run_failed"
    assert error.calc_run_id is not None
    assert len(error.formula_errors) == 1
    failed = db.get(PayrollCalcRun, error.calc_run_id)
    assert failed is not None
    assert failed.status is PayrollCalcRunStatus.FAILED
    assert failed.summary is not None
    assert failed.summary["formula_error_count"] == 1
    assert failed.summary["formula_errors"][0]["code"] == "formula_division_by_zero"
    assert failed.summary["formula_errors"][0]["employee_no"] == "E0001"

    current = _result_for(db, first, people[0].id)
    assert {
        key: (value.value, value.produced_by_run_id)
        for key, value in _values(db, current).items()
    } == prior_values


def test_consistency_failure_writes_five_violations_and_no_results(
    db: Session,
) -> None:
    overrides = {
        "normal_pay": "90",
        "addon_sum": "10",
        "gross": "95",
        "deduct_sum": "-5",
        "net": "95",
    }
    bundle, people, _ = _db_setup(db, overrides=overrides)

    with pytest.raises(DomainError) as exc_info:
        _run(db, bundle)

    error = exc_info.value
    assert error.code == "formula_consistency_failed"
    assert len(error.violations) == 5
    failed = db.get(PayrollCalcRun, error.calc_run_id)
    assert failed is not None
    assert failed.summary is not None
    assert failed.summary["violation_count"] == 5
    assert failed.summary["violations"][0]["check"] == "normal_pay"
    month_row = db.exec(
        select(PayrollMonth).where(
            col(PayrollMonth.company_id) == bundle.company.id,
            col(PayrollMonth.month) == MONTH,
        )
    ).one()
    assert (
        db.exec(
            select(PayrollResult).where(
                col(PayrollResult.payroll_month_id) == month_row.id
            )
        ).all()
        == []
    )


def test_unconfigured_position_fails_with_employee_blockers(
    db: Session,
) -> None:
    bundle = create_config_bundle(db)
    bare_position = create_position(db, company=bundle.company)
    person = create_scope_employee(
        db,
        bundle,
        employee_no="E0099",
        position=bare_position,
        hire_date=date(2025, 1, 1),
    )
    add_monthly_inputs(
        db, company_id=bundle.company.id, month=MONTH, employees=[person]
    )
    lock_attendance(db, company=bundle.company, month=MONTH, employees=[person])

    with pytest.raises(DomainError) as exc_info:
        _run(db, bundle)

    assert exc_info.value.code == "position_unconfigured"
    assert exc_info.value.blockers is not None
    assert exc_info.value.blockers[0].id == person.id


def test_inactive_composition_fails_with_employee_blockers(
    db: Session,
) -> None:
    bundle, people, _ = _db_setup(db)
    bundle.composition.is_active = False
    db.add(bundle.composition)
    db.commit()

    with pytest.raises(DomainError) as exc_info:
        _run(db, bundle)

    assert exc_info.value.code == "inactive_reference"
    assert exc_info.value.blocker_count == 1


def test_no_employees_in_scope_fails_the_run(db: Session) -> None:
    bundle = create_config_bundle(db)

    with pytest.raises(DomainError) as exc_info:
        _run(db, bundle)

    assert exc_info.value.code == "no_employees_in_scope"
    run = db.exec(
        select(PayrollCalcRun).order_by(col(PayrollCalcRun.started_at).desc())
    ).first()
    assert run is not None
    assert run.status is PayrollCalcRunStatus.FAILED


def test_timeout_fails_the_run_without_results(db: Session) -> None:
    bundle, _, month_row = _db_setup(db)

    with pytest.raises(DomainError) as exc_info:
        _run(db, bundle, deadline_seconds=-1)

    assert exc_info.value.code == "calc_timeout"
    failed = db.get(PayrollCalcRun, exc_info.value.calc_run_id)
    assert failed is not None
    assert failed.status is PayrollCalcRunStatus.FAILED
    assert failed.error_code == "calc_timeout"
    db.refresh(month_row)
    assert month_row.status is PayrollMonthStatus.DRAFT
    assert (
        db.exec(
            select(PayrollResult).where(
                col(PayrollResult.payroll_month_id) == month_row.id
            )
        ).all()
        == []
    )


def test_concurrent_calculation_is_rejected(db: Session) -> None:
    bundle, _, _ = _db_setup(db)

    with month_state.calculation_lock(db, bundle.company.id, MONTH):
        with pytest.raises(DomainError) as exc_info:
            _run(db, bundle)

    assert exc_info.value.code == "calc_in_progress"


def test_historical_recalculation_uses_the_previous_configuration_snapshot(
    db: Session,
) -> None:
    bundle, people, _ = _db_setup(db)
    first = _run(db, bundle)
    first_result = _result_for(db, first, people[0].id)
    first_base_pay = _values(db, first_result)["base_pay"].value

    bundle.version.base_salary = Decimal("20000.00")
    bundle.version.total_package = Decimal("24000.00")
    db.add(bundle.version)
    db.commit()

    second = _run(db, bundle)
    second_result = _result_for(db, second, people[0].id)

    assert _values(db, second_result)["base_pay"].value == first_base_pay
    assert (
        second.config_snapshot["positions"][str(bundle.position.id)]["composition"][
            "amounts"
        ]["base_salary"]
        == "10000.00"
    )


def test_current_month_recalculation_uses_the_latest_configuration(
    db: Session,
) -> None:
    month = current_payroll_month()
    bundle, people, _ = _db_setup(db, month=month)
    first = _run(db, bundle, month=month)
    first_result = _result_for(db, first, people[0].id)
    first_base_pay = _values(db, first_result)["base_pay"].value

    bundle.version.base_salary = Decimal("20000.00")
    bundle.version.total_package = Decimal("24000.00")
    db.add(bundle.version)
    db.commit()

    second = _run(db, bundle, month=month)
    second_result = _result_for(db, second, people[0].id)

    assert _values(db, second_result)["base_pay"].value != first_base_pay
    assert (
        second.config_snapshot["positions"][str(bundle.position.id)]["composition"][
            "amounts"
        ]["base_salary"]
        == "20000.00"
    )


def test_successful_calculation_clears_config_stale(db: Session) -> None:
    month = current_payroll_month()
    bundle, _, month_row = _db_setup(db, month=month)
    month_row.config_stale = True
    month_row.config_stale_detail = {"entity_type": "calc_scheme"}
    db.add(month_row)
    db.commit()

    _run(db, bundle, month=month)

    db.refresh(month_row)
    assert month_row.config_stale is False
    assert month_row.config_stale_detail is None


def test_scope_removal_deletes_results_and_new_employees_are_added(
    db: Session,
) -> None:
    bundle, people, _ = _db_setup(db, employees=2)
    first = _run(db, bundle)
    assert (
        len(
            db.exec(
                select(PayrollResult).where(
                    col(PayrollResult.payroll_month_id) == first.payroll_month_id
                )
            ).all()
        )
        == 2
    )

    people[1].resign_date = date(2026, 8, 31)
    people[1].status = EmployeeStatus.RESIGNED
    db.add(people[1])
    newcomer = create_scope_employee(
        db,
        bundle,
        employee_no="E0003",
        hire_date=date(2025, 1, 1),
    )
    db.commit()
    add_monthly_inputs(
        db,
        company_id=bundle.company.id,
        month=MONTH,
        employees=[newcomer],
        values={"phone_allowance": "0.00"},
    )
    attendance_month = db.exec(
        select(AttendanceMonth).where(
            col(AttendanceMonth.company_id) == bundle.company.id,
            col(AttendanceMonth.month) == MONTH,
        )
    ).one()
    attendance_run = db.exec(
        select(CalcRun).where(col(CalcRun.attendance_month_id) == attendance_month.id)
    ).one()
    create_attendance_month_summary(
        db,
        company_id=bundle.company.id,
        attendance_month_id=attendance_month.id,
        calc_run_id=attendance_run.id,
        employee_id=newcomer.id,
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

    second = _run(db, bundle)

    remaining = db.exec(
        select(PayrollResult).where(
            col(PayrollResult.payroll_month_id) == second.payroll_month_id
        )
    ).all()
    assert {row.employee_id for row in remaining} == {
        people[0].id,
        newcomer.id,
    }
    assert _values(db, _result_for(db, second, people[0].id))["net"].value == (
        Decimal("14628.16")
    )


def test_inactive_field_values_are_retained_with_their_producer(
    db: Session,
) -> None:
    month = current_payroll_month()
    bundle, people, _ = _db_setup(db, month=month)
    custom = SalaryFieldDef(
        field_key="meal_allowance",
        label="餐补",
        category=SalaryFieldCategory.REFERENCE,
        calc_mode=SalaryFieldCalcMode.FIXED,
        fixed_value=Decimal("200.00"),
        display_order=1000,
    )
    db.add(custom)
    db.commit()
    db.refresh(custom)

    first = _run(db, bundle, month=month)
    first_result = _result_for(db, first, people[0].id)
    first_custom = _values(db, first_result)["meal_allowance"]
    assert first_custom.value == Decimal("200.00")

    custom.is_active = False
    db.add(custom)
    db.commit()
    second = _run(db, bundle, month=month)
    second_result = _result_for(db, second, people[0].id)
    values = _values(db, second_result)

    assert values["meal_allowance"].value == Decimal("200.00")
    assert values["meal_allowance"].produced_by_run_id == first.id
    assert values["base_pay"].produced_by_run_id == second.id


def test_failed_run_after_success_leaves_month_calculated(db: Session) -> None:
    month = current_payroll_month()
    bundle, _, month_row = _db_setup(db, month=month)
    _run(db, bundle, month=month)
    field = db.exec(
        select(SalaryFieldDef).where(col(SalaryFieldDef.field_key) == "base_pay")
    ).one()
    db.add(
        CalcSchemeFormula(
            calc_scheme_id=bundle.scheme.id,
            field_def_id=field.id,
            formula_expr="1 / 0",
        )
    )
    db.commit()

    with pytest.raises(DomainError):
        _run(db, bundle, month=month)

    db.refresh(month_row)
    assert month_row.status is PayrollMonthStatus.CALCULATED


def test_unexpected_adapter_error_is_recorded_as_a_failed_run(
    db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    bundle, _, month_row = _db_setup(db)

    def boom(*_args, **_kwargs):
        raise RuntimeError("adapter exploded")

    monkeypatch.setattr(context, "resolve_config_for_run", boom)

    with pytest.raises(DomainError) as exc_info:
        _run(db, bundle)

    assert exc_info.value.code == "calc_run_failed"
    failed = db.get(PayrollCalcRun, exc_info.value.calc_run_id)
    assert failed is not None
    assert failed.status is PayrollCalcRunStatus.FAILED
    assert failed.error_message == "薪资核算失败"
    db.refresh(month_row)
    assert month_row.status is PayrollMonthStatus.DRAFT


def test_config_change_during_calculation_marks_current_month_stale(
    db: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    month = current_payroll_month()
    bundle, _, month_row = _db_setup(db, month=month)
    operator = create_random_user(db)
    original = runner.run_calculation

    def racing_run(request):
        outcome = original(request)
        other = Session(bind=db.get_bind())
        try:
            revisions.append_revision(
                other,
                entity_type=PayrollConfigEntityType.CALC_SCHEME,
                entity_id=bundle.scheme.id,
                snapshot={"calc_code": bundle.scheme.calc_code},
                change_note=None,
                actor=operator,
            )
            config_staleness.mark_calc_scheme_months_stale(
                other,
                company_id=bundle.company.id,
                calc_scheme_id=bundle.scheme.id,
            )
            other.commit()
        finally:
            other.close()
        return outcome

    monkeypatch.setattr(runner, "run_calculation", racing_run)

    run = _run(db, bundle, month=month)

    assert run.status is PayrollCalcRunStatus.SUCCEEDED
    db.refresh(month_row)
    assert month_row.config_stale is True
    assert month_row.config_stale_detail is not None
    assert (
        month_row.config_stale_detail["reason"] == "config_changed_during_calculation"
    )
