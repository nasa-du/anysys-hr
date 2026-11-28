"""Catalog, validation, and trial orchestration for payroll formulas.

The pure engine lives in ``app.services.payroll.formula``. This module is the
only place that reads configuration, monthly inputs, and locked attendance for
the three formula endpoints; it never writes payroll rows.
"""

import time
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from dataclasses import field as dataclass_field
from datetime import date
from decimal import Decimal
from typing import Literal

from sqlmodel import Session, col, select

from app.core.errors import DomainError
from app.enums import PayrollGlobalParamType, SalaryFieldCalcMode
from app.models import (
    CalcScheme,
    CalcSchemeFormula,
    CompensationComposition,
    CompensationCompositionVersion,
    Employee,
    PayrollGlobalParam,
    PayrollInputValue,
    PayrollMonth,
    PayrollMonthInput,
    Position,
    PositionPayrollConfig,
    SalaryFieldDef,
    WorkdayParam,
)
from app.schemas_payroll.common import FormulaErrorPublic
from app.schemas_payroll.formulas import (
    AttendanceSourcePublic,
    FormulaCatalogPublic,
    FormulaFieldPublic,
    FormulaFunctionPublic,
    FormulaParameterPublic,
    FormulaTrialFieldPublic,
    FormulaTrialPublic,
    FormulaTrialRequest,
    FormulaTrialViolationPublic,
    FormulaValidationPublic,
    FormulaWarningPublic,
)
from app.services.attendance.read_contract import (
    AttendanceSource,
    read_locked_month_summary,
)
from app.services.companies import get_company_or_404
from app.services.payroll.errors import (
    PAYROLL_ERROR_MESSAGES,
    FormulaErrorCode,
    PayrollErrorCode,
)
from app.services.payroll.formula import (
    ENGINE_VERSION,
    FUNCTIONS,
    WORKDAY_PARAMETER_KEYS,
    ConsistencyViolation,
    FieldCatalog,
    FieldMeta,
    FormulaError,
    compile_formula,
    evaluate_prepared_partial,
    field_format,
    prepare_scheme,
    validate_formula_set,
)
from app.services.payroll.formula.catalog import WORKDAY_PARAMETER_LABELS
from app.services.payroll.formula.scheme import SchemeFieldResult
from app.services.payroll.formula.validation import CoverageWarning

SAMPLE_LABEL = "合成样例"

COMPOSITION_AMOUNT_KEYS = (
    "base_salary",
    "hightemp_subsidy",
    "performance_salary",
    "overtime_pay",
    "confidentiality_allowance",
    "social_subsidy",
    "noncompete_subsidy",
    "total_package",
)

SYNTHETIC_COMPOSITION = {
    "base_salary": Decimal("5000.00"),
    "hightemp_subsidy": Decimal("0.00"),
    "performance_salary": Decimal("1000.00"),
    "overtime_pay": Decimal("500.00"),
    "confidentiality_allowance": Decimal("0.00"),
    "social_subsidy": Decimal("0.00"),
    "noncompete_subsidy": Decimal("0.00"),
    "total_package": Decimal("6500.00"),
}

SYNTHETIC_WORKDAY_PARAMS: dict[str, Decimal] = {
    "avg_pay_days": Decimal("21.75"),
    "work_hours": Decimal("8.00"),
    "ot_mult_weekday": Decimal("1.50"),
    "ot_mult_weekend": Decimal("2.00"),
    "ot_mult_holiday": Decimal("3.00"),
    "min_wage": Decimal("2040.00"),
}

SYNTHETIC_ATTENDANCE_VALUES: dict[str, Decimal] = {
    "weekday_full": Decimal("21.0"),
    "weekend_full": Decimal("9.0"),
    "weekday_attended": Decimal("21.0"),
    "weekend_attended": Decimal("9.0"),
    "paid_leave_days": Decimal("0.0"),
    "ot_weekday_hours": Decimal("0.00"),
    "ot_weekend_hours": Decimal("0.00"),
    "ot_holiday_hours": Decimal("0.00"),
    "attendance_deduct": Decimal("0.00"),
}

ATTENDANCE_VALUE_KEYS = tuple(SYNTHETIC_ATTENDANCE_VALUES)

BATCH_WALL_CLOCK_SECONDS = 60.0


@dataclass(frozen=True, slots=True)
class BatchDeadline:
    """Wall-clock guard for one calculation or trial batch."""

    seconds: float = BATCH_WALL_CLOCK_SECONDS
    started_at: float = dataclass_field(default_factory=time.monotonic)

    def check(self) -> None:
        if time.monotonic() - self.started_at >= self.seconds:
            raise FormulaError(
                FormulaErrorCode.LIMIT_EXCEEDED,
                message=f"公式核算超过 {self.seconds:g} 秒",
            )


@dataclass(frozen=True, slots=True)
class _TrialContext:
    mode: Literal["employee", "synthetic"]
    sample_label: str | None
    catalog: FieldCatalog
    inputs: dict[str, Decimal]
    params: dict[str, Decimal]
    overrides: dict[str, str]
    attendance: AttendanceSource | None


def decimal_string(value: Decimal) -> str:
    """Serialize a Decimal without scientific notation or implicit rounding."""
    return format(value, "f")


_DISPLAY_QUANTA = {
    "money": Decimal("0.01"),
    "days": Decimal("0.1"),
    "hours": Decimal("0.01"),
}


def _display_value(value: Decimal, format_value: str) -> Decimal:
    """Expose a value at its field format without changing the underlying math."""
    quantum = _DISPLAY_QUANTA.get(format_value)
    if quantum is None:
        return value
    return value.quantize(quantum)


def _load_field_rows(session: Session) -> list[SalaryFieldDef]:
    return list(
        session.exec(
            select(SalaryFieldDef).order_by(
                col(SalaryFieldDef.display_order), col(SalaryFieldDef.field_key)
            )
        ).all()
    )


def _field_meta(row: SalaryFieldDef) -> FieldMeta:
    return FieldMeta(
        field_key=row.field_key,
        label=row.label,
        category=row.category,
        calc_mode=row.calc_mode,
        source_key=row.source_key,
        default_formula=row.default_formula,
        fixed_value=row.fixed_value,
        display_order=row.display_order,
        visible=row.visible,
        is_system=row.is_system,
        is_active=row.is_active,
    )


def _numeric_global_params(session: Session) -> list[PayrollGlobalParam]:
    return list(
        session.exec(
            select(PayrollGlobalParam)
            .where(
                PayrollGlobalParam.is_active,
                PayrollGlobalParam.value_type == PayrollGlobalParamType.NUMBER,
            )
            .order_by(
                col(PayrollGlobalParam.display_order), col(PayrollGlobalParam.key)
            )
        ).all()
    )


def _load_catalog(
    session: Session,
) -> tuple[FieldCatalog, list[PayrollGlobalParam]]:
    rows = _load_field_rows(session)
    numeric_globals = _numeric_global_params(session)
    parameter_keys = set(WORKDAY_PARAMETER_KEYS) | {
        param.key for param in numeric_globals
    }
    catalog = FieldCatalog(
        fields=(_field_meta(row) for row in rows),
        parameter_keys=parameter_keys,
    )
    return catalog, numeric_globals


def _public_formula_error(error: FormulaError) -> FormulaErrorPublic:
    return FormulaErrorPublic(
        code=error.code.value,
        message=error.message,
        field_key=error.field_key,
        position=error.position,
        params=error.params or None,
    )


def _public_warning(warning: CoverageWarning) -> FormulaWarningPublic:
    return FormulaWarningPublic(
        code=warning.code,
        message=warning.message,
        field_key=warning.field_key,
        field_keys=list(warning.field_keys),
    )


def _scheme_overrides(session: Session, calc_scheme_id: uuid.UUID) -> dict[str, str]:
    rows = session.exec(
        select(CalcSchemeFormula, SalaryFieldDef)
        .join(
            SalaryFieldDef,
            col(CalcSchemeFormula.field_def_id) == col(SalaryFieldDef.id),
        )
        .where(CalcSchemeFormula.calc_scheme_id == calc_scheme_id)
    ).all()
    return {field.field_key: formula.formula_expr for formula, field in rows}


def _load_scheme(session: Session, calc_scheme_id: uuid.UUID) -> CalcScheme:
    scheme = session.get(CalcScheme, calc_scheme_id)
    if scheme is None:
        raise DomainError(PayrollErrorCode.NOT_FOUND, "计算方案不存在")
    return scheme


def get_catalog(session: Session, *, company_id: uuid.UUID) -> FormulaCatalogPublic:
    """Return the engine vocabulary and field metadata for the editor."""
    get_company_or_404(session, company_id)
    catalog, numeric_globals = _load_catalog(session)

    numeric_parameters: list[FormulaParameterPublic] = [
        FormulaParameterPublic(key=key, label=label, kind="workday")
        for key, label in WORKDAY_PARAMETER_LABELS.items()
    ]
    numeric_parameters.extend(
        FormulaParameterPublic(key=param.key, label=param.label, kind="global")
        for param in numeric_globals
    )

    return FormulaCatalogPublic(
        engine_version=ENGINE_VERSION,
        functions=[
            FormulaFunctionPublic(
                name=spec.name,
                min_args=spec.min_args,
                max_args=spec.max_args,
                description=spec.description,
            )
            for spec in FUNCTIONS.values()
        ],
        numeric_parameters=numeric_parameters,
        fields=[_catalog_field(field) for field in catalog.fields],
    )


def _catalog_field(field: FieldMeta) -> FormulaFieldPublic:
    format_value = field_format(field.field_key, field.category)
    return FormulaFieldPublic(
        field_key=field.field_key,
        label=field.label,
        category=field.category,
        calc_mode=field.calc_mode,
        source_key=field.source_key,
        default_formula=field.default_formula,
        fixed_value=(
            _display_value(field.fixed_value, format_value)
            if field.fixed_value is not None
            else None
        ),
        display_order=field.display_order,
        visible=field.visible,
        is_system=field.is_system,
        is_active=field.is_active,
        format=format_value,
    )


def validate_formula(
    session: Session,
    *,
    field_key: str,
    formula: str,
    calc_scheme_id: uuid.UUID | None = None,
) -> FormulaValidationPublic:
    """Validate one draft formula in its effective scheme context."""
    catalog, _ = _load_catalog(session)
    field = catalog.fields_by_key.get(field_key)
    if field is None:
        error = FormulaError(
            FormulaErrorCode.UNKNOWN_FIELD,
            field_key=field_key,
            message=f"未知字段 {field_key}",
            params={"reference": field_key},
        )
        return FormulaValidationPublic(
            valid=False,
            field_key=field_key,
            formula_errors=[_public_formula_error(error)],
        )

    if field.calc_mode is not SalaryFieldCalcMode.FORMULA:
        error = FormulaError(
            FormulaErrorCode.TYPE_ERROR,
            field_key=field_key,
            message=f"字段 {field.label} 不是公式字段，不能保存公式",
        )
        return FormulaValidationPublic(
            valid=False,
            field_key=field_key,
            formula_errors=[_public_formula_error(error)],
        )

    overrides: dict[str, str] = {}
    if calc_scheme_id is not None:
        scheme = _load_scheme(session, calc_scheme_id)
        overrides = _scheme_overrides(session, scheme.id)

    draft_catalog = catalog
    if not field.is_active:
        draft_catalog = FieldCatalog(
            fields=(
                replace(field, is_active=True)
                if field.field_key == field_key
                else field
                for field in catalog.fields
            ),
            parameter_keys=catalog.parameter_keys,
        )

    overrides[field_key] = formula
    result = validate_formula_set(draft_catalog, overrides, active_only=True)

    normalized_formula: str | None = None
    dependencies: list[str] = []
    compiled = result.compiled.get(field_key)
    if compiled is not None:
        normalized_formula = compiled.normalized_formula
        dependencies = list(compiled.dependencies)
    else:
        try:
            compiled = compile_formula(formula, field_key=field_key, catalog=catalog)
        except FormulaError:
            pass
        else:
            normalized_formula = compiled.normalized_formula
            dependencies = list(compiled.dependencies)

    return FormulaValidationPublic(
        valid=result.valid,
        field_key=field_key,
        normalized_formula=normalized_formula,
        dependencies=dependencies,
        topological_order=list(result.topological_order),
        formula_errors=[_public_formula_error(error) for error in result.errors],
        warnings=[_public_warning(warning) for warning in result.warnings],
    )


def _workday_params(
    session: Session, workday_param_id: uuid.UUID
) -> dict[str, Decimal]:
    workday = session.get(WorkdayParam, workday_param_id)
    if workday is None:
        raise DomainError(PayrollErrorCode.INVALID_REFERENCE, "工作日参数不存在")
    return {
        "avg_pay_days": workday.avg_pay_days,
        "work_hours": workday.work_hours,
        "ot_mult_weekday": workday.ot_mult_weekday,
        "ot_mult_weekend": workday.ot_mult_weekend,
        "ot_mult_holiday": workday.ot_mult_holiday,
        "min_wage": workday.min_wage,
    }


def _global_param_values(
    numeric_globals: Sequence[PayrollGlobalParam],
) -> dict[str, Decimal]:
    return {
        param.key: param.numeric_value
        for param in numeric_globals
        if param.numeric_value is not None
    }


def _composition_values(
    version: CompensationCompositionVersion,
) -> dict[str, Decimal]:
    return {key: getattr(version, key) for key in COMPOSITION_AMOUNT_KEYS}


def _attendance_inputs(source: AttendanceSource) -> dict[str, Decimal]:
    values = source.values
    return {
        "weekday_full": values.weekday_full,
        "weekend_full": values.weekend_full,
        "weekday_attended": values.weekday_attended,
        "weekend_attended": values.weekend_attended,
        "paid_leave_days": values.paid_leave_days,
        "ot_weekday_hours": values.ot_weekday_hours,
        "ot_weekend_hours": values.ot_weekend_hours,
        "ot_holiday_hours": values.ot_holiday_hours,
        "attendance_deduct": values.attendance_deduct,
    }


def _public_attendance_source(source: AttendanceSource) -> AttendanceSourcePublic:
    return AttendanceSourcePublic(
        attendance_month_id=source.attendance_month_id,
        attendance_snapshot_id=source.attendance_snapshot_id,
        attendance_snapshot_version=source.attendance_snapshot_version,
        attendance_calc_run_id=source.attendance_calc_run_id,
        calc_version=source.calc_version,
        rules_version=source.rules_version,
        locked_at=source.locked_at,
        values={
            key: decimal_string(getattr(source.values, key))
            for key in ATTENDANCE_VALUE_KEYS
        },
    )


def _trial_scheme(
    session: Session,
    calc_scheme_id: uuid.UUID,
    *,
    company_id: uuid.UUID,
    request_provided: bool,
) -> CalcScheme:
    """Resolve a trial scheme, distinguishing request ids from assembly ids."""
    scheme = session.get(CalcScheme, calc_scheme_id)
    if scheme is None or scheme.company_id != company_id:
        code = (
            PayrollErrorCode.NOT_FOUND
            if request_provided
            else PayrollErrorCode.INVALID_REFERENCE
        )
        raise DomainError(code, "计算方案不存在")
    if not scheme.is_active:
        raise DomainError(PayrollErrorCode.INACTIVE_REFERENCE, "计算方案已停用")
    return scheme


def _synthetic_context(
    session: Session,
    *,
    company_id: uuid.UUID,
    calc_scheme_id: uuid.UUID | None,
) -> _TrialContext:
    catalog, numeric_globals = _load_catalog(session)
    inputs = dict(SYNTHETIC_COMPOSITION)
    _materialize_missing_imports(catalog, inputs)
    inputs.update(SYNTHETIC_ATTENDANCE_VALUES)

    overrides: dict[str, str] = {}
    if calc_scheme_id is not None:
        scheme = _trial_scheme(
            session,
            calc_scheme_id,
            company_id=company_id,
            request_provided=True,
        )
        overrides = _scheme_overrides(session, scheme.id)

    params = dict(SYNTHETIC_WORKDAY_PARAMS)
    params.update(_global_param_values(numeric_globals))
    return _TrialContext(
        mode="synthetic",
        sample_label=SAMPLE_LABEL,
        catalog=catalog,
        inputs=inputs,
        params=params,
        overrides=overrides,
        attendance=None,
    )


def _employee_context(
    session: Session,
    *,
    company_id: uuid.UUID,
    month: date,
    employee_id: uuid.UUID,
    calc_scheme_id: uuid.UUID | None,
) -> _TrialContext:
    employee = session.get(Employee, employee_id)
    if employee is None:
        raise DomainError(PayrollErrorCode.NOT_FOUND, "员工不存在")
    position = session.get(Position, employee.position_id)
    if position is None or position.company_id != company_id:
        raise DomainError(PayrollErrorCode.NOT_FOUND, "员工不存在")

    assembly = session.exec(
        select(PositionPayrollConfig).where(
            PositionPayrollConfig.position_id == position.id
        )
    ).first()
    if assembly is None:
        raise DomainError(
            PayrollErrorCode.POSITION_UNCONFIGURED,
            PAYROLL_ERROR_MESSAGES[PayrollErrorCode.POSITION_UNCONFIGURED],
        )

    composition = session.get(CompensationComposition, assembly.comp_id)
    if composition is None or composition.company_id != company_id:
        raise DomainError(PayrollErrorCode.INVALID_REFERENCE, "薪资构成不存在")
    if not composition.is_active:
        raise DomainError(PayrollErrorCode.INACTIVE_REFERENCE, "薪资构成已停用")

    if calc_scheme_id is not None:
        scheme = _trial_scheme(
            session,
            calc_scheme_id,
            company_id=company_id,
            request_provided=True,
        )
    else:
        scheme = _trial_scheme(
            session,
            assembly.calc_scheme_id,
            company_id=company_id,
            request_provided=False,
        )

    workday = session.get(WorkdayParam, assembly.workday_param_id)
    if workday is None or workday.company_id != company_id:
        raise DomainError(PayrollErrorCode.INVALID_REFERENCE, "工作日参数不存在")
    if not workday.is_active:
        raise DomainError(PayrollErrorCode.INACTIVE_REFERENCE, "工作日参数已停用")

    version = session.exec(
        select(CompensationCompositionVersion)
        .where(CompensationCompositionVersion.comp_id == composition.id)
        .order_by(col(CompensationCompositionVersion.version_no).desc())
    ).first()
    if version is None:
        raise DomainError(PayrollErrorCode.INVALID_REFERENCE, "薪资构成缺少金额版本")

    inputs = _composition_values(version)
    inputs.update(
        _payroll_month_inputs(
            session, company_id=company_id, month=month, employee_id=employee_id
        )
    )
    catalog, numeric_globals = _load_catalog(session)
    _materialize_missing_imports(catalog, inputs)
    attendance = read_locked_month_summary(
        session, company_id=company_id, month=month, employee_id=employee_id
    )
    inputs.update(_attendance_inputs(attendance))

    params = _workday_params(session, workday.id)
    params.update(_global_param_values(numeric_globals))

    return _TrialContext(
        mode="employee",
        sample_label=None,
        catalog=catalog,
        inputs=inputs,
        params=params,
        overrides=_scheme_overrides(session, scheme.id),
        attendance=attendance,
    )


def _materialize_missing_imports(
    catalog: FieldCatalog, inputs: dict[str, Decimal]
) -> None:
    """Absent monthly inputs are zero before evaluation (spec 6.6)."""
    for field in catalog.fields:
        if (
            field.is_active
            and field.calc_mode is SalaryFieldCalcMode.IMPORT
            and field.source_key is not None
        ):
            inputs.setdefault(field.source_key, Decimal("0.00"))


def _payroll_month_inputs(
    session: Session, *, company_id: uuid.UUID, month: date, employee_id: uuid.UUID
) -> dict[str, Decimal]:
    payroll_month = session.exec(
        select(PayrollMonth).where(
            PayrollMonth.company_id == company_id,
            PayrollMonth.month == month.replace(day=1),
        )
    ).first()
    if payroll_month is None:
        return {}
    rows = session.exec(
        select(PayrollInputValue, SalaryFieldDef)
        .join(
            SalaryFieldDef,
            col(PayrollInputValue.field_def_id) == col(SalaryFieldDef.id),
        )
        .join(
            PayrollMonthInput,
            col(PayrollInputValue.input_id) == col(PayrollMonthInput.id),
        )
        .where(
            PayrollMonthInput.payroll_month_id == payroll_month.id,
            PayrollMonthInput.employee_id == employee_id,
        )
    ).all()
    return {field.field_key: value.value for value, field in rows}


def _draft_error(
    catalog: FieldCatalog, field_key: str, formula: str | None
) -> FormulaError | None:
    field = catalog.fields_by_key.get(field_key)
    if field is None:
        return FormulaError(
            FormulaErrorCode.UNKNOWN_FIELD,
            field_key=field_key,
            message=f"未知字段 {field_key}",
            params={"reference": field_key},
        )
    if not field.is_active:
        return FormulaError(
            FormulaErrorCode.INACTIVE_FIELD,
            field_key=field_key,
            message=f"字段 {field.label} 已停用，不能试算",
        )
    if field.calc_mode is not SalaryFieldCalcMode.FORMULA:
        return FormulaError(
            FormulaErrorCode.TYPE_ERROR,
            field_key=field_key,
            message=f"字段 {field.label} 不是公式字段",
        )
    if formula is not None:
        try:
            compile_formula(formula, field_key=field_key, catalog=catalog)
        except FormulaError as error:
            return error
    return None


def _trial_field(result: SchemeFieldResult) -> FormulaTrialFieldPublic:
    format_value = field_format(result.field_key, result.category)
    return FormulaTrialFieldPublic(
        field_key=result.field_key,
        label=result.label,
        category=result.category,
        calc_mode=result.calc_mode,
        source=result.source,
        source_key=result.source_key,
        formula=result.formula,
        value=(
            _display_value(result.value, format_value)
            if result.value is not None
            else None
        ),
        format=format_value,
    )


def _trial_fields(
    catalog: FieldCatalog, results: Mapping[str, SchemeFieldResult]
) -> list[FormulaTrialFieldPublic]:
    return [
        _trial_field(results[field.field_key])
        for field in catalog.fields
        if field.is_active and field.field_key in results
    ]


def _trial_violations(
    violations: Sequence[ConsistencyViolation],
) -> list[FormulaTrialViolationPublic]:
    return [
        FormulaTrialViolationPublic(
            check=violation.check,
            expected=decimal_string(violation.expected),
            actual=decimal_string(violation.actual),
        )
        for violation in violations
    ]


def _trial_error(
    context: _TrialContext,
    error: FormulaError,
    attendance_source: AttendanceSourcePublic | None,
    *,
    fields: list[FormulaTrialFieldPublic] | None = None,
) -> FormulaTrialPublic:
    return FormulaTrialPublic(
        mode=context.mode,
        sample_label=context.sample_label,
        engine_version=ENGINE_VERSION,
        fields=fields or [],
        formula_errors=[_public_formula_error(error)],
        attendance_source=attendance_source,
    )


def trial_formula(
    session: Session, *, request: FormulaTrialRequest
) -> FormulaTrialPublic:
    """Evaluate a field graph for an employee/month or the synthetic sample."""
    get_company_or_404(session, request.company_id)
    month = date.fromisoformat(f"{request.month}-01")
    deadline = BatchDeadline()

    use_synthetic = request.sample or request.employee_id is None
    if use_synthetic:
        context = _synthetic_context(
            session,
            company_id=request.company_id,
            calc_scheme_id=request.calc_scheme_id,
        )
    else:
        assert request.employee_id is not None
        context = _employee_context(
            session,
            company_id=request.company_id,
            month=month,
            employee_id=request.employee_id,
            calc_scheme_id=request.calc_scheme_id,
        )

    catalog = context.catalog
    attendance_source = (
        _public_attendance_source(context.attendance)
        if context.attendance is not None
        else None
    )
    overrides = dict(context.overrides)
    if request.field_key is not None:
        draft_error = _draft_error(catalog, request.field_key, request.formula)
        if draft_error is not None:
            return _trial_error(context, draft_error, attendance_source)
        if request.formula is not None:
            overrides[request.field_key] = request.formula

    evaluation = None
    try:
        deadline.check()
        prepared = prepare_scheme(catalog, overrides)
        evaluation = evaluate_prepared_partial(
            prepared,
            inputs=context.inputs,
            params=context.params,
        )
        deadline.check()
    except FormulaError as error:
        fields = (
            _trial_fields(catalog, evaluation.fields) if evaluation is not None else []
        )
        return _trial_error(context, error, attendance_source, fields=fields)

    fields = _trial_fields(catalog, evaluation.fields)
    if evaluation.error is not None:
        return _trial_error(context, evaluation.error, attendance_source, fields=fields)
    return FormulaTrialPublic(
        mode=context.mode,
        sample_label=context.sample_label,
        engine_version=ENGINE_VERSION,
        fields=fields,
        violations=_trial_violations(evaluation.violations),
        warnings=[_public_warning(warning) for warning in evaluation.warnings],
        attendance_source=attendance_source,
    )
