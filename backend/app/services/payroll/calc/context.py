"""Database adapter: persisted configuration, scope, and input contracts.

Resolves the latest company configuration into the kernel's frozen
``ConfigContract`` (including the JSON snapshot recorded on the run), derives
the payroll employee scope with attribution snapshots, and materializes
current-state monthly inputs. Historical months reuse the last successful
run's configuration snapshot (spec 8.4); their current inputs and attendance
are still read fresh.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping, Sequence
from dataclasses import replace
from datetime import date
from decimal import Decimal

from sqlmodel import Session, col, select

from app.core.errors import DomainError
from app.enums import (
    PayrollCalcRunStatus,
    PayrollConfigEntityType,
    PayrollInputSource,
    PayrollResultSource,
    SalaryFieldCalcMode,
)
from app.models import (
    CalcScheme,
    CompensationComposition,
    CompensationCompositionVersion,
    CostCenter,
    Department,
    PayrollCalcRun,
    PayrollGlobalParam,
    PayrollInputValue,
    PayrollMonth,
    PayrollMonthSnapshot,
    Position,
    PositionPayrollConfig,
    WorkdayParam,
)
from app.services.payroll import field_catalog, import_columns, input_values, revisions
from app.services.payroll.calc.contracts import (
    COMPOSITION_AMOUNT_KEYS,
    CONFIG_SNAPSHOT_VERSION,
    CompositionContract,
    ConfigContract,
    ConfigField,
    EmployeeContract,
    InputContract,
    InputValueContract,
    PathNode,
    PositionContract,
    SchemeContract,
    WorkdayContract,
)
from app.services.payroll.common import (
    blocked_by_employees,
    current_payroll_month,
)
from app.services.payroll.errors import PAYROLL_ERROR_MESSAGES, PayrollErrorCode
from app.services.payroll.formula import (
    ENGINE_VERSION,
    FieldCatalog,
    formula_hash,
    normalize_formula,
)
from app.services.payroll.formula.catalog import ATTENDANCE_FIELD_KEYS
from app.services.payroll.formula_config import load_scheme_overrides

POSITION_UNCONFIGURED_MESSAGE = "有 {count} 名员工的岗位未装配薪资"
INACTIVE_CONFIG_MESSAGE = "有 {count} 名员工的岗位薪资装配引用了已停用的配置"


def _employee_identity(
    employee: EmployeeContract,
) -> tuple[uuid.UUID, str, str]:
    return employee.employee_id, employee.employee_no, employee.employee_name


def _path_nodes(
    item_id: uuid.UUID,
    parents: Mapping[uuid.UUID, uuid.UUID | None],
    labels: Mapping[uuid.UUID, tuple[str, str]],
) -> tuple[PathNode, ...]:
    nodes: list[PathNode] = []
    seen: set[uuid.UUID] = set()
    current: uuid.UUID | None = item_id
    while current is not None and current not in seen:
        seen.add(current)
        code, name = labels[current]
        nodes.append(PathNode(id=current, code=code, name=name))
        current = parents[current]
    nodes.reverse()
    return tuple(nodes)


def _department_maps(
    session: Session, company_id: uuid.UUID
) -> tuple[dict[uuid.UUID, Department], dict[uuid.UUID, tuple[PathNode, ...]]]:
    rows = list(
        session.exec(
            select(Department).where(col(Department.company_id) == company_id)
        ).all()
    )
    departments = {row.id: row for row in rows}
    parents = {row.id: row.parent_id for row in rows}
    labels = {row.id: (row.dept_code, row.dept_name) for row in rows}
    paths = {row.id: _path_nodes(row.id, parents, labels) for row in rows}
    return departments, paths


def _cost_center_maps(
    session: Session, company_id: uuid.UUID
) -> tuple[dict[uuid.UUID, CostCenter], dict[uuid.UUID, tuple[PathNode, ...]]]:
    rows = list(
        session.exec(
            select(CostCenter).where(col(CostCenter.company_id) == company_id)
        ).all()
    )
    centers = {row.id: row for row in rows}
    parents = {row.id: row.parent_id for row in rows}
    labels = {row.id: (row.cost_org_code, row.cost_org_name) for row in rows}
    paths = {row.id: _path_nodes(row.id, parents, labels) for row in rows}
    return centers, paths


def _assemblies_for_company(
    session: Session, company_id: uuid.UUID
) -> dict[uuid.UUID, PositionPayrollConfig]:
    rows = session.exec(
        select(PositionPayrollConfig, Position)
        .join(Position, col(PositionPayrollConfig.position_id) == col(Position.id))
        .where(col(Position.company_id) == company_id)
    ).all()
    return {assembly.position_id: assembly for assembly, _ in rows}


def resolve_employee_scope(
    session: Session,
    *,
    company_id: uuid.UUID,
    month: date,
) -> tuple[EmployeeContract, ...]:
    """Return in-scope employees with their frozen attribution snapshot.

    An employee whose position lacks a payroll assembly blocks the run and is
    listed as a blocker (spec 7.6 and 8.7).
    """
    employees = import_columns.scoped_employees(
        session, company_id=company_id, month=month
    )
    if not employees:
        raise DomainError(
            PayrollErrorCode.NO_EMPLOYEES_IN_SCOPE,
            PAYROLL_ERROR_MESSAGES[PayrollErrorCode.NO_EMPLOYEES_IN_SCOPE],
        )
    departments, department_paths = _department_maps(session, company_id)
    positions = {
        row.id: row
        for row in session.exec(
            select(Position).where(col(Position.company_id) == company_id)
        ).all()
    }
    centers, center_paths = _cost_center_maps(session, company_id)
    assemblies = _assemblies_for_company(session, company_id)

    unconfigured = [
        employee for employee in employees if employee.position_id not in assemblies
    ]
    if unconfigured:
        raise blocked_by_employees(
            PayrollErrorCode.POSITION_UNCONFIGURED,
            POSITION_UNCONFIGURED_MESSAGE.format(count=len(unconfigured)),
            [
                (employee.id, employee.employee_no, employee.name)
                for employee in unconfigured
            ],
        )

    raw: list[EmployeeContract] = []
    for employee in employees:
        department = departments.get(employee.dept_id)
        position = positions.get(employee.position_id)
        if department is None or position is None:
            raise DomainError(
                PayrollErrorCode.INVALID_REFERENCE,
                "员工归属的部门或岗位不存在",
            )
        center = centers.get(employee.cost_org_id) if employee.cost_org_id else None
        assembly = assemblies[employee.position_id]
        raw.append(
            EmployeeContract(
                employee_id=employee.id,
                employee_no=employee.employee_no,
                employee_name=employee.name,
                dept_id=department.id,
                dept_code=department.dept_code,
                dept_name=department.dept_name,
                dept_path=department_paths[department.id],
                position_id=position.id,
                position_code=position.position_code,
                position_name=position.position_name,
                cost_org_id=center.id if center is not None else None,
                cost_org_code=center.cost_org_code if center is not None else None,
                cost_org_name=center.cost_org_name if center is not None else None,
                cost_org_path=center_paths[center.id] if center is not None else (),
                calc_scheme_id=assembly.calc_scheme_id,
            )
        )
    return tuple(raw)


def _scheme_contracts(
    session: Session,
    *,
    catalog: FieldCatalog,
    scheme_ids: Sequence[uuid.UUID],
) -> dict[uuid.UUID, SchemeContract]:
    if not scheme_ids:
        return {}
    schemes = {
        row.id: row
        for row in session.exec(
            select(CalcScheme).where(col(CalcScheme.id).in_(scheme_ids))
        ).all()
    }
    overrides_by_scheme = load_scheme_overrides(session, list(scheme_ids))
    result: dict[uuid.UUID, SchemeContract] = {}
    for scheme_id, scheme in schemes.items():
        overrides = overrides_by_scheme.get(scheme_id, {})
        effective: dict[str, str] = {}
        for field in catalog.formula_fields():
            if not field.is_active:
                continue
            text = overrides.get(field.field_key) or field.default_formula or ""
            effective[field.field_key] = normalize_formula(text) if text.strip() else ""
        result[scheme_id] = SchemeContract(
            id=scheme.id,
            calc_code=scheme.calc_code,
            calc_name=scheme.calc_name,
            is_active=scheme.is_active,
            overrides=overrides,
            effective_formulas=effective,
            formula_hash=formula_hash(effective),
        )
    return result


def _latest_composition_versions(
    session: Session, company_id: uuid.UUID
) -> dict[uuid.UUID, CompensationCompositionVersion]:
    rows = session.exec(
        select(CompensationCompositionVersion, CompensationComposition)
        .join(
            CompensationComposition,
            col(CompensationCompositionVersion.comp_id)
            == col(CompensationComposition.id),
        )
        .where(col(CompensationComposition.company_id) == company_id)
        .order_by(
            col(CompensationCompositionVersion.comp_id),
            col(CompensationCompositionVersion.version_no).desc(),
        )
    ).all()
    latest: dict[uuid.UUID, CompensationCompositionVersion] = {}
    for version, _composition in rows:
        latest.setdefault(version.comp_id, version)
    return latest


def _position_contracts(
    session: Session,
    *,
    company_id: uuid.UUID,
) -> dict[uuid.UUID, PositionContract]:
    positions = {
        row.id: row
        for row in session.exec(
            select(Position).where(col(Position.company_id) == company_id)
        ).all()
    }
    assemblies = _assemblies_for_company(session, company_id)
    if not assemblies:
        return {}
    composition_ids = {assembly.comp_id for assembly in assemblies.values()}
    compositions = {
        row.id: row
        for row in session.exec(
            select(CompensationComposition).where(
                col(CompensationComposition.id).in_(composition_ids)
            )
        ).all()
    }
    versions = {
        comp_id: version
        for comp_id, version in _latest_composition_versions(
            session, company_id
        ).items()
        if comp_id in composition_ids
    }
    workday_ids = {assembly.workday_param_id for assembly in assemblies.values()}
    workdays = {
        row.id: row
        for row in session.exec(
            select(WorkdayParam).where(col(WorkdayParam.id).in_(workday_ids))
        ).all()
    }
    result: dict[uuid.UUID, PositionContract] = {}
    for position_id, assembly in assemblies.items():
        position = positions.get(position_id)
        composition = compositions.get(assembly.comp_id)
        workday = workdays.get(assembly.workday_param_id)
        if position is None or composition is None or workday is None:
            continue
        version = versions.get(composition.id)
        amounts = (
            {key: getattr(version, key) for key in COMPOSITION_AMOUNT_KEYS}
            if version is not None
            else {}
        )
        result[position_id] = PositionContract(
            id=position.id,
            position_code=position.position_code,
            position_name=position.position_name,
            calc_scheme_id=assembly.calc_scheme_id,
            workday_param_id=workday.id,
            workday=WorkdayContract(
                id=workday.id,
                workday_code=workday.workday_code,
                workday_name=workday.workday_name,
                is_active=workday.is_active,
                avg_pay_days=workday.avg_pay_days,
                work_hours=workday.work_hours,
                ot_mult_weekday=workday.ot_mult_weekday,
                ot_mult_weekend=workday.ot_mult_weekend,
                ot_mult_holiday=workday.ot_mult_holiday,
                min_wage=workday.min_wage,
            ),
            composition=CompositionContract(
                id=composition.id,
                comp_code=composition.comp_code,
                comp_name=composition.comp_name,
                version_no=version.version_no if version is not None else 0,
                is_active=composition.is_active,
                amounts=amounts,
            ),
        )
    return result


def revision_vector(
    session: Session, *, company_id: uuid.UUID
) -> dict[str, dict[str, int]]:
    """Return every value-affecting configuration revision for one company."""
    field_ids = [row.id for row in field_catalog.load_field_rows(session)]
    global_param_ids = [
        row.id for row in session.exec(select(PayrollGlobalParam)).all()
    ]
    schemes = list(
        session.exec(
            select(CalcScheme).where(col(CalcScheme.company_id) == company_id)
        ).all()
    )
    workdays = list(
        session.exec(
            select(WorkdayParam).where(col(WorkdayParam.company_id) == company_id)
        ).all()
    )
    compositions = list(
        session.exec(
            select(CompensationComposition).where(
                col(CompensationComposition.company_id) == company_id
            )
        ).all()
    )
    assemblies = _assemblies_for_company(session, company_id)

    field_revisions = revisions.latest_revision_numbers(
        session,
        entity_type=PayrollConfigEntityType.SALARY_FIELD_DEF,
        entity_ids=field_ids,
    )
    global_revisions = revisions.latest_revision_numbers(
        session,
        entity_type=PayrollConfigEntityType.PAYROLL_GLOBAL_PARAM,
        entity_ids=global_param_ids,
    )
    scheme_revisions = revisions.latest_revision_numbers(
        session,
        entity_type=PayrollConfigEntityType.CALC_SCHEME,
        entity_ids=[row.id for row in schemes],
    )
    workday_revisions = revisions.latest_revision_numbers(
        session,
        entity_type=PayrollConfigEntityType.WORKDAY_PARAM,
        entity_ids=[row.id for row in workdays],
    )
    assembly_revisions = revisions.latest_revision_numbers(
        session,
        entity_type=PayrollConfigEntityType.POSITION_PAYROLL_CONFIG,
        entity_ids=list(assemblies),
    )
    versions = _latest_composition_versions(session, company_id)

    return {
        PayrollConfigEntityType.SALARY_FIELD_DEF.value: {
            str(field_id): field_revisions.get(field_id, 0) for field_id in field_ids
        },
        PayrollConfigEntityType.PAYROLL_GLOBAL_PARAM.value: {
            str(param_id): global_revisions.get(param_id, 0)
            for param_id in global_param_ids
        },
        PayrollConfigEntityType.CALC_SCHEME.value: {
            str(row.id): scheme_revisions.get(row.id, 0) for row in schemes
        },
        PayrollConfigEntityType.WORKDAY_PARAM.value: {
            str(row.id): workday_revisions.get(row.id, 0) for row in workdays
        },
        PayrollConfigEntityType.COMPENSATION_COMPOSITION.value: {
            str(row.id): versions[row.id].version_no
            for row in compositions
            if row.id in versions
        },
        PayrollConfigEntityType.POSITION_PAYROLL_CONFIG.value: {
            str(position_id): assembly_revisions.get(position_id, 0)
            for position_id in assemblies
        },
    }


def resolve_latest_config(session: Session, *, company_id: uuid.UUID) -> ConfigContract:
    """Resolve the company's current configuration into a frozen contract."""
    catalog, numeric_globals = field_catalog.load_catalog(session)
    rows = field_catalog.load_field_rows(session)
    fields = tuple(
        ConfigField(field_def_id=row.id, meta=field_catalog.field_meta(row))
        for row in rows
    )
    assemblies = _assemblies_for_company(session, company_id)
    schemes = _scheme_contracts(
        session,
        catalog=catalog,
        scheme_ids=sorted(
            {assembly.calc_scheme_id for assembly in assemblies.values()}, key=str
        ),
    )
    return ConfigContract(
        schema_version=CONFIG_SNAPSHOT_VERSION,
        engine_version=ENGINE_VERSION,
        config_revision_vector=revision_vector(session, company_id=company_id),
        catalog=catalog,
        fields=fields,
        global_params={
            param.key: param.numeric_value
            for param in numeric_globals
            if param.numeric_value is not None
        },
        schemes=schemes,
        positions=_position_contracts(session, company_id=company_id),
    )


def validate_scope_configuration(
    config: ConfigContract, employees: Sequence[EmployeeContract]
) -> None:
    """Block unconfigured positions and inactive referenced configuration."""
    unconfigured: list[EmployeeContract] = []
    inactive: list[EmployeeContract] = []
    for employee in employees:
        position = config.positions.get(employee.position_id)
        scheme = config.schemes.get(employee.calc_scheme_id)
        if position is None or scheme is None or position.composition.version_no < 1:
            unconfigured.append(employee)
            continue
        if not (
            position.composition.is_active
            and position.workday.is_active
            and scheme.is_active
        ):
            inactive.append(employee)
    if unconfigured:
        raise blocked_by_employees(
            PayrollErrorCode.POSITION_UNCONFIGURED,
            POSITION_UNCONFIGURED_MESSAGE.format(count=len(unconfigured)),
            [_employee_identity(employee) for employee in unconfigured],
        )
    if inactive:
        raise blocked_by_employees(
            PayrollErrorCode.INACTIVE_REFERENCE,
            INACTIVE_CONFIG_MESSAGE.format(count=len(inactive)),
            [_employee_identity(employee) for employee in inactive],
        )


def resolve_input_contract(
    session: Session,
    *,
    month_row: PayrollMonth,
    employees: Sequence[EmployeeContract],
    catalog: FieldCatalog,
) -> InputContract:
    """Freeze current-state monthly values; absent importables are zero."""
    stored = input_values.values_by_employee(session, month_row.id)
    scope_ids = tuple(employee.employee_id for employee in employees)
    importable = [
        field
        for field in catalog.fields
        if field.is_active
        and field.calc_mode is SalaryFieldCalcMode.IMPORT
        and field.field_key not in ATTENDANCE_FIELD_KEYS
    ]
    values: dict[uuid.UUID, dict[str, InputValueContract]] = {}
    for employee in employees:
        employee_values = stored.get(employee.employee_id, {})
        values[employee.employee_id] = {
            field.field_key: _input_value(employee_values.get(field.field_key))
            for field in importable
        }
    out_of_scope = tuple(sorted(set(stored) - set(scope_ids), key=str))
    return InputContract(
        input_version=month_row.input_version,
        employee_ids=scope_ids,
        values=values,
        out_of_scope_employee_ids=out_of_scope,
    )


def _input_value(row: PayrollInputValue | None) -> InputValueContract:
    if row is None:
        return InputValueContract(
            value=Decimal("0.00"), source=PayrollResultSource.IMPORT
        )
    source = (
        PayrollResultSource.MANUAL
        if row.source is PayrollInputSource.MANUAL
        else PayrollResultSource.IMPORT
    )
    return InputValueContract(
        value=row.value, source=source, source_batch_id=row.source_batch_id
    )


def last_successful_run(session: Session, month_id: uuid.UUID) -> PayrollCalcRun | None:
    return session.exec(
        select(PayrollCalcRun)
        .where(
            col(PayrollCalcRun.payroll_month_id) == month_id,
            col(PayrollCalcRun.status) == PayrollCalcRunStatus.SUCCEEDED,
        )
        .order_by(
            col(PayrollCalcRun.started_at).desc(),
            col(PayrollCalcRun.id).desc(),
        )
    ).first()


def has_paid_snapshot(session: Session, month_id: uuid.UUID) -> bool:
    return (
        session.exec(
            select(PayrollMonthSnapshot.id).where(
                col(PayrollMonthSnapshot.payroll_month_id) == month_id
            )
        ).first()
        is not None
    )


def is_historical_month(session: Session, month_row: PayrollMonth) -> bool:
    """Historical = before the current Shanghai calendar month, or ever paid."""
    return month_row.month < current_payroll_month() or has_paid_snapshot(
        session, month_row.id
    )


def resolve_config_for_run(
    session: Session, *, company_id: uuid.UUID, month_row: PayrollMonth
) -> tuple[ConfigContract, bool]:
    """Resolve the latest config, or copy a historical run's snapshot."""
    historical = is_historical_month(session, month_row)
    if historical:
        previous = last_successful_run(session, month_row.id)
        if previous is not None:
            snapshot = ConfigContract.from_snapshot(previous.config_snapshot)
            return replace(snapshot, engine_version=ENGINE_VERSION), True
    return resolve_latest_config(session, company_id=company_id), historical
