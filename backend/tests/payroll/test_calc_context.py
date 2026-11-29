"""Configuration, scope, and input contract resolution for calculation.

Seam: ``app.services.payroll.calc.context``. The adapter must freeze the
latest configuration for current months, copy a historical month's last
successful snapshot, materialize absent monthly inputs as zero, and block
unconfigured or inactive assemblies with employee details (spec 7.6, 8.4,
8.5).
"""

from datetime import UTC, date, datetime
from decimal import Decimal

import pytest
from sqlmodel import Session, col, select

from app.core.errors import DomainError
from app.enums import (
    EmployeeStatus,
    PayrollCalcRunStatus,
    PayrollCalcRunTrigger,
    PayrollConfigEntityType,
    PayrollInputSource,
    PayrollMonthStatus,
    PayrollResultSource,
)
from app.models import (
    CalcSchemeFormula,
    CompensationCompositionVersion,
    PayrollCalcRun,
    PayrollInputValue,
    PayrollMonth,
    PayrollMonthInput,
    PayrollMonthSnapshot,
    SalaryFieldDef,
)
from app.services.payroll import revisions
from app.services.payroll.calc import context
from app.services.payroll.calc.contracts import ConfigContract, InputValueContract
from app.services.payroll.common import current_payroll_month
from app.services.payroll.formula.catalog import ATTENDANCE_FIELD_KEYS
from tests.payroll.calc_fixtures import (
    add_monthly_inputs,
    create_config_bundle,
    create_payroll_month_row,
    create_scope_employee,
)
from tests.utils.factories import (
    create_cost_center,
    create_department,
    create_position,
)
from tests.utils.user import create_random_user

MONTH = date(2026, 9, 1)


def test_latest_config_resolves_fields_parameters_schemes_and_positions(
    db: Session,
) -> None:
    bundle = create_config_bundle(
        db,
        overrides={"normal_pay": "ROUND(100, 2)"},
    )

    config = context.resolve_latest_config(db, company_id=bundle.company.id)

    assert config.schema_version == 1
    assert config.engine_version == "1.0.0"
    assert len(config.fields) == 32
    assert config.global_params["tax_threshold"] == Decimal("5000.00")
    scheme = config.schemes[bundle.scheme.id]
    assert scheme.overrides == {"normal_pay": "ROUND(100, 2)"}
    assert scheme.effective_formulas["normal_pay"] == "ROUND(100, 2)"
    assert scheme.effective_formulas["net"] == "ROUND(gross + deduct_sum, 2)"
    position = config.positions[bundle.position.id]
    assert position.composition.amounts["base_salary"] == Decimal("10000.00")
    assert position.workday.avg_pay_days == Decimal("21.75")
    assert position.composition.version_no == 1


def test_config_snapshot_is_json_safe_and_reloads_for_historical_runs(
    db: Session,
) -> None:
    bundle = create_config_bundle(
        db,
        overrides={"addon_sum": "ROUND(SUM(paid_leave_pay, ot_subsidy), 2)"},
    )
    config = context.resolve_latest_config(db, company_id=bundle.company.id)

    snapshot = config.to_snapshot()
    assert isinstance(snapshot["global_params"]["tax_threshold"], str)
    assert isinstance(snapshot["positions"][str(bundle.position.id)], dict)
    assert snapshot["schemes"][str(bundle.scheme.id)]["overrides"] == {
        "addon_sum": "ROUND(SUM(paid_leave_pay, ot_subsidy), 2)"
    }

    reloaded = ConfigContract.from_snapshot(snapshot)
    assert reloaded.catalog.parameter_keys == config.catalog.parameter_keys
    assert reloaded.schemes[bundle.scheme.id].effective_formulas == (
        config.schemes[bundle.scheme.id].effective_formulas
    )
    assert reloaded.positions[bundle.position.id].composition.amounts == (
        config.positions[bundle.position.id].composition.amounts
    )
    assert reloaded.config_revision_vector == config.config_revision_vector


def test_scope_is_inclusive_and_snapshots_department_and_cost_paths(
    db: Session,
) -> None:
    bundle = create_config_bundle(db)
    parent_dept = create_department(db, company=bundle.company)
    child_dept = create_department(db, company=bundle.company, parent=parent_dept)
    parent_center = create_cost_center(db, company=bundle.company)
    child_center = create_cost_center(db, company=bundle.company, parent=parent_center)
    employee = create_scope_employee(
        db,
        bundle,
        employee_no="E0002",
        employee_name="张三",
        dept=child_dept,
        cost_org=child_center,
        hire_date=date(2026, 9, 15),
    )
    create_scope_employee(
        db,
        bundle,
        employee_no="E0001",
        dept=parent_dept,
        hire_date=date(2025, 1, 1),
        resign_date=date(2026, 9, 10),
        status=EmployeeStatus.RESIGNED,
    )
    create_scope_employee(
        db,
        bundle,
        employee_no="E0003",
        hire_date=date(2026, 10, 1),
    )
    create_scope_employee(
        db,
        bundle,
        employee_no="E0004",
        hire_date=date(2025, 1, 1),
        resign_date=date(2026, 8, 31),
        status=EmployeeStatus.RESIGNED,
    )

    contracts = context.resolve_employee_scope(
        db, company_id=bundle.company.id, month=MONTH
    )

    assert [contract.employee_no for contract in contracts] == ["E0001", "E0002"]
    target = contracts[1]
    assert target.employee_id == employee.id
    assert [node.code for node in target.dept_path] == [
        parent_dept.dept_code,
        child_dept.dept_code,
    ]
    assert [node.code for node in target.cost_org_path] == [
        parent_center.cost_org_code,
        child_center.cost_org_code,
    ]
    assert target.cost_org_code == child_center.cost_org_code
    assert target.calc_scheme_id == bundle.scheme.id


def test_scope_blocks_a_position_without_assembly(db: Session) -> None:
    bundle = create_config_bundle(db)
    bare_position = create_position(db, company=bundle.company)
    employee = create_scope_employee(
        db,
        bundle,
        employee_no="E0099",
        position=bare_position,
        hire_date=date(2025, 1, 1),
    )

    with pytest.raises(DomainError) as exc_info:
        context.resolve_employee_scope(db, company_id=bundle.company.id, month=MONTH)

    error = exc_info.value
    assert error.code == "position_unconfigured"
    assert error.blocker_count == 1
    assert error.blockers is not None
    assert error.blockers[0].id == employee.id
    assert error.blockers[0].code == "E0099"


def test_scope_blocks_no_employees_in_scope(db: Session) -> None:
    bundle = create_config_bundle(db)

    with pytest.raises(DomainError) as exc_info:
        context.resolve_employee_scope(db, company_id=bundle.company.id, month=MONTH)

    assert exc_info.value.code == "no_employees_in_scope"


def test_inactive_composition_blocks_the_run_with_employee_details(
    db: Session,
) -> None:
    bundle = create_config_bundle(db)
    create_scope_employee(db, bundle, employee_no="E0001", hire_date=date(2025, 1, 1))
    bundle.composition.is_active = False
    db.add(bundle.composition)
    db.commit()
    config = context.resolve_latest_config(db, company_id=bundle.company.id)
    employees = context.resolve_employee_scope(
        db, company_id=bundle.company.id, month=MONTH
    )

    with pytest.raises(DomainError) as exc_info:
        context.validate_scope_configuration(config, employees)

    assert exc_info.value.code == "inactive_reference"
    assert exc_info.value.blocker_count == 1


def test_input_contract_materializes_zero_and_keeps_provenance(
    db: Session,
) -> None:
    bundle = create_config_bundle(db)
    employee = create_scope_employee(
        db, bundle, employee_no="E0001", hire_date=date(2025, 1, 1)
    )
    outside = create_scope_employee(
        db,
        bundle,
        employee_no="E0002",
        hire_date=date(2025, 1, 1),
        resign_date=date(2026, 8, 1),
        status=EmployeeStatus.RESIGNED,
    )
    month_row = add_monthly_inputs(
        db,
        company_id=bundle.company.id,
        month=MONTH,
        employees=[employee],
        values={"phone_allowance": "123.45"},
        source=PayrollInputSource.MANUAL,
    )
    input_row = db.exec(
        select(PayrollMonthInput).where(
            col(PayrollMonthInput.payroll_month_id) == month_row.id,
            col(PayrollMonthInput.employee_id) == employee.id,
        )
    ).one()
    field = db.exec(
        select(SalaryFieldDef).where(col(SalaryFieldDef.field_key) == "phone_allowance")
    ).one()
    value_row = db.exec(
        select(PayrollInputValue).where(
            col(PayrollInputValue.input_id) == input_row.id,
            col(PayrollInputValue.field_def_id) == field.id,
        )
    ).one()
    assert value_row.value == Decimal("123.45")
    # A second employee row outside the scope is preserved as an ignored warning.
    add_monthly_inputs(
        db,
        company_id=bundle.company.id,
        month=MONTH,
        employees=[outside],
        values={"phone_allowance": "5.00"},
    )

    catalog = context.resolve_latest_config(db, company_id=bundle.company.id).catalog
    employees = context.resolve_employee_scope(
        db, company_id=bundle.company.id, month=MONTH
    )
    contract = context.resolve_input_contract(
        db,
        month_row=db.get(PayrollMonth, month_row.id),
        employees=employees,
        catalog=catalog,
    )

    assert contract.input_version == 2
    assert contract.employee_ids == (employee.id,)
    assert contract.out_of_scope_employee_ids == (outside.id,)
    values = contract.values[employee.id]
    assert values["phone_allowance"].value == Decimal("123.45")
    assert values["phone_allowance"].source is PayrollResultSource.MANUAL
    assert values["car_allowance"] == InputValueContract(
        value=Decimal("0.00"), source=PayrollResultSource.IMPORT
    )
    importable = [
        field
        for field in catalog.fields
        if field.is_active
        and field.calc_mode.value == "import"
        and field.field_key not in ATTENDANCE_FIELD_KEYS
    ]
    assert set(values) == {field.field_key for field in importable}
    snapshot = contract.to_snapshot()
    assert snapshot["employee_ids"] == [str(employee.id)]
    assert snapshot["values"][str(employee.id)]["phone_allowance"]["source"] == (
        "manual"
    )


def _successful_run(
    db: Session,
    *,
    month_row: PayrollMonth,
    config_snapshot: dict,
) -> PayrollCalcRun:
    run = PayrollCalcRun(
        payroll_month_id=month_row.id,
        trigger=PayrollCalcRunTrigger.INITIAL,
        status=PayrollCalcRunStatus.SUCCEEDED,
        config_snapshot_version=1,
        config_snapshot=config_snapshot,
        input_version=0,
        input_snapshot={"input_version": 0, "employee_ids": [], "values": {}},
        started_at=datetime.now(UTC),
        finished_at=datetime.now(UTC),
    )
    db.add(run)
    db.commit()
    db.refresh(run)
    return run


def test_historical_month_copies_the_last_successful_config_snapshot(
    db: Session,
) -> None:
    bundle = create_config_bundle(db)
    config = context.resolve_latest_config(db, company_id=bundle.company.id)
    month_row = create_payroll_month_row(db, company=bundle.company, month=MONTH)
    _successful_run(db, month_row=month_row, config_snapshot=config.to_snapshot())

    bundle.composition.is_active = True
    bundle.version.base_salary = Decimal("20000.00")
    bundle.version.total_package = Decimal("24000.00")
    db.add(bundle.version)
    field = db.exec(
        select(SalaryFieldDef).where(col(SalaryFieldDef.field_key) == "normal_pay")
    ).one()
    db.add(
        CalcSchemeFormula(
            calc_scheme_id=bundle.scheme.id,
            field_def_id=field.id,
            formula_expr="ROUND(1, 2)",
        )
    )
    db.commit()

    historical_config, historical = context.resolve_config_for_run(
        db, company_id=bundle.company.id, month_row=month_row
    )

    assert historical is True
    assert historical_config.positions[bundle.position.id].composition.amounts[
        "base_salary"
    ] == Decimal("10000.00")
    assert historical_config.schemes[bundle.scheme.id].overrides == {}
    assert historical_config.engine_version == "1.0.0"


def test_historical_month_without_a_successful_run_uses_latest_config(
    db: Session,
) -> None:
    bundle = create_config_bundle(db)
    month_row = create_payroll_month_row(db, company=bundle.company, month=MONTH)

    config, historical = context.resolve_config_for_run(
        db, company_id=bundle.company.id, month_row=month_row
    )

    assert historical is True
    assert config.positions[bundle.position.id].composition.amounts[
        "base_salary"
    ] == Decimal("10000.00")


def test_current_month_uses_latest_config_and_clears_stale_flag(
    db: Session,
) -> None:
    bundle = create_config_bundle(db)
    current = current_payroll_month()
    month_row = create_payroll_month_row(
        db,
        company=bundle.company,
        month=current,
        status=PayrollMonthStatus.CALCULATED,
        config_stale=True,
    )

    config, historical = context.resolve_config_for_run(
        db, company_id=bundle.company.id, month_row=month_row
    )

    assert historical is False
    assert config.positions[bundle.position.id].composition.amounts[
        "base_salary"
    ] == Decimal("10000.00")


def test_paid_month_is_historical_even_in_the_current_calendar_month(
    db: Session,
) -> None:
    bundle = create_config_bundle(db)
    current = current_payroll_month()
    month_row = create_payroll_month_row(db, company=bundle.company, month=current)
    config = context.resolve_latest_config(db, company_id=bundle.company.id)
    run = _successful_run(db, month_row=month_row, config_snapshot=config.to_snapshot())
    operator = create_random_user(db)
    db.add(
        PayrollMonthSnapshot(
            payroll_month_id=month_row.id,
            calc_run_id=run.id,
            version=1,
            paid_at=datetime.now(UTC),
            paid_by=operator.id,
            paid_by_name="管理员",
            payload={},
        )
    )
    db.commit()

    _, historical = context.resolve_config_for_run(
        db, company_id=bundle.company.id, month_row=month_row
    )

    assert historical is True


def test_revision_vector_tracks_configuration_changes(db: Session) -> None:
    bundle = create_config_bundle(db)
    before = context.revision_vector(db, company_id=bundle.company.id)

    assert len(before["salary_field_def"]) == 32
    assert before["calc_scheme"][str(bundle.scheme.id)] == 0
    assert before["compensation_composition"][str(bundle.composition.id)] == 1

    operator = create_random_user(db)
    revisions.append_revision(
        db,
        entity_type=PayrollConfigEntityType.CALC_SCHEME,
        entity_id=bundle.scheme.id,
        snapshot={"calc_code": bundle.scheme.calc_code},
        change_note=None,
        actor=operator,
    )
    db.commit()
    after = context.revision_vector(db, company_id=bundle.company.id)

    assert after["calc_scheme"][str(bundle.scheme.id)] == 1
    assert after != before


def test_composition_version_change_updates_the_revision_vector(
    db: Session,
) -> None:
    bundle = create_config_bundle(db)
    before = context.revision_vector(db, company_id=bundle.company.id)
    db.add(
        CompensationCompositionVersion(
            comp_id=bundle.composition.id,
            version_no=2,
            base_salary=Decimal("12000.00"),
            hightemp_subsidy=Decimal("300.00"),
            performance_salary=Decimal("2000.00"),
            overtime_pay=Decimal("1000.00"),
            confidentiality_allowance=Decimal("500.00"),
            social_subsidy=Decimal("200.00"),
            noncompete_subsidy=Decimal("0.00"),
            total_package=Decimal("16000.00"),
        )
    )
    db.commit()
    after = context.revision_vector(db, company_id=bundle.company.id)

    assert after["compensation_composition"][str(bundle.composition.id)] == 2
    assert after != before
