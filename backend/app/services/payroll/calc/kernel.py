"""Pure payroll calculation kernel.

Consumes frozen contracts and produces per-employee field values, sources,
effective formulas, warnings, capped violations/formula errors, and each
result's attendance-source snapshot. It imports no SQLAlchemy, FastAPI, or
database code and never touches stored rows.

Evaluation follows spec 6.6: formulas are compiled per scheme once, evaluated
in the engine's deterministic topological order, missing source values and
formula runtime errors fail the employee (and therefore the run), and the five
category-anchored consistency checks are strong. Violations and formula errors
are collected up to the request cap while their totals keep counting.
"""

from __future__ import annotations

import time
import uuid
from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from app.enums import PayrollResultSource, SalaryFieldCalcMode
from app.services.payroll.calc.contracts import (
    AttendanceContract,
    CalculationOutcome,
    CalculationRequest,
    EmployeeContract,
    EmployeeResult,
    FieldResult,
    FormulaErrorEntry,
    InputContract,
    InputValueContract,
    PositionContract,
    ViolationEntry,
    WarningEntry,
    decimal_text,
)
from app.services.payroll.errors import FormulaErrorCode, PayrollErrorCode
from app.services.payroll.formula.catalog import (
    ATTENDANCE_FIELD_KEYS,
    FieldCatalog,
    FieldMeta,
)
from app.services.payroll.formula.dependencies import ConsistencyViolation
from app.services.payroll.formula.errors import FormulaError
from app.services.payroll.formula.scheme import (
    PreparedScheme,
    SchemeEvaluation,
    evaluate_prepared_partial,
    prepare_scheme,
)

TOTAL_FIELD_KEYS: tuple[str, ...] = (
    "normal_pay",
    "addon_sum",
    "gross",
    "deduct_sum",
    "net",
)

# ``deduct_sum`` is normally negative by construction; only the positive-side
# totals and net can signal a negative-pay warning.
NEGATIVE_TOTAL_KEYS: tuple[str, ...] = (
    "normal_pay",
    "addon_sum",
    "gross",
    "net",
)

NEGATIVE_NET_WARNING = "negative_net"
OUT_OF_SCOPE_WARNING = "out_of_scope_input_ignored"
CONFIG_STALE_WARNING = "config_stale"


class CalculationTimeout(Exception):
    """The batch wall-clock deadline expired before the run finished."""


class CalculationContractError(ValueError):
    """The frozen contract is incomplete; the adapter should have blocked it."""


@dataclass
class _Capped:
    maximum: int
    items: list[Any]
    total: int = 0

    @classmethod
    def create(cls, maximum: int) -> _Capped:
        return cls(maximum=maximum, items=[])

    def add(self, item: Any) -> None:
        self.total += 1
        if len(self.items) < self.maximum:
            self.items.append(item)

    def extend(self, items: Iterable[Any]) -> None:
        for item in items:
            self.add(item)


def run_calculation(request: CalculationRequest) -> CalculationOutcome:
    """Evaluate every in-scope employee and return the run outcome."""
    started = time.monotonic()
    config = request.config
    catalog = config.catalog
    field_ids = config.field_def_ids()
    employees = request.employees
    employee_count = len(employees)

    prepared, prepare_errors = _prepare_schemes(request)

    warnings: _Capped = _Capped.create(request.max_entries)
    warning_counts: Counter[str] = Counter()
    formula_errors: _Capped = _Capped.create(request.max_entries)
    violations: _Capped = _Capped.create(request.max_entries)

    def add_warning(entry: WarningEntry) -> None:
        warnings.add(entry)
        warning_counts[entry.code] += 1

    for scheme_id in sorted(prepared, key=str):
        for coverage in prepared[scheme_id].warnings:
            add_warning(
                WarningEntry(
                    code=coverage.code,
                    message=coverage.message,
                    field_key=coverage.field_key,
                    field_keys=coverage.field_keys,
                    calc_scheme_id=scheme_id,
                )
            )

    if request.config_stale:
        add_warning(
            WarningEntry(
                code=CONFIG_STALE_WARNING,
                message="本月配置已更新，核算结果可能不是最新配置",
            )
        )

    for employee_id in request.inputs.out_of_scope_employee_ids:
        add_warning(
            WarningEntry(
                code=OUT_OF_SCOPE_WARNING,
                message=f"员工 {employee_id} 不在本月核算范围，其月度输入已忽略",
                employee_id=employee_id,
            )
        )

    negative_net_count = 0
    evaluated: list[EmployeeResult] = []

    for employee in employees:
        _check_deadline(request.deadline_at)
        position = config.positions.get(employee.position_id)
        scheme = config.schemes.get(employee.calc_scheme_id)
        if position is None or scheme is None:
            raise CalculationContractError(
                f"employee {employee.employee_no} has no position or scheme contract"
            )
        scheme_error = prepare_errors.get(scheme.id)
        if scheme_error is not None:
            formula_errors.add(_formula_entry(employee, scheme_error))
            continue

        evaluation = _evaluate_employee(
            request,
            employee=employee,
            position=position,
            prepared=prepared[scheme.id],
            catalog=catalog,
            field_ids=field_ids,
        )
        if isinstance(evaluation, FormulaError):
            formula_errors.add(_formula_entry(employee, evaluation))
            continue
        if isinstance(evaluation, tuple):
            violations.extend(evaluation)
            continue

        result = evaluation
        evaluated.append(result)
        negative_fields = _negative_totals(result)
        if negative_fields:
            add_warning(
                WarningEntry(
                    code=NEGATIVE_NET_WARNING,
                    message=(
                        f"员工 {employee.employee_no} {employee.employee_name} "
                        f"的合计字段为负数："
                        + "、".join(
                            catalog.fields_by_key[key].label for key in negative_fields
                        )
                    ),
                    employee_id=employee.employee_id,
                    employee_no=employee.employee_no,
                    employee_name=employee.employee_name,
                    field_keys=negative_fields,
                )
            )
        if (result.values().get("net") or Decimal(0)) < 0:
            negative_net_count += 1

    _check_deadline(request.deadline_at)
    success = formula_errors.total == 0 and violations.total == 0
    results = tuple(evaluated) if success else ()
    totals = (
        _totals(results) if success else dict.fromkeys(TOTAL_FIELD_KEYS, Decimal(0))
    )
    elapsed = time.monotonic() - started
    if formula_errors.total:
        error_code = PayrollErrorCode.CALC_RUN_FAILED
    elif violations.total:
        error_code = PayrollErrorCode.FORMULA_CONSISTENCY_FAILED
    else:
        error_code = None
    return CalculationOutcome(
        success=success,
        results=results,
        employee_count=employee_count,
        totals=totals,
        negative_net_count=negative_net_count,
        warnings=tuple(warnings.items),
        warning_count=warnings.total,
        warning_counts=dict(warning_counts),
        formula_errors=tuple(formula_errors.items),
        formula_error_count=formula_errors.total,
        violations=tuple(violations.items),
        violation_count=violations.total,
        elapsed_seconds=elapsed,
        error_code=error_code,
    )


def summary_payload(outcome: CalculationOutcome) -> dict[str, Any]:
    """Serialize the run summary persisted on ``payroll_calc_run.summary``."""
    summary: dict[str, Any] = {
        "employee_count": outcome.employee_count,
        "result_count": len(outcome.results),
        "totals": {key: decimal_text(value) for key, value in outcome.totals.items()},
        "negative_net_count": outcome.negative_net_count,
        "warning_count": outcome.warning_count,
        "warning_counts": dict(outcome.warning_counts),
        "warnings": [warning.payload() for warning in outcome.warnings],
        "formula_error_count": outcome.formula_error_count,
        "violation_count": outcome.violation_count,
        "elapsed_ms": int(round(outcome.elapsed_seconds * 1000)),
    }
    if not outcome.success:
        summary["formula_errors"] = [
            entry.payload() for entry in outcome.formula_errors
        ]
        summary["violations"] = [entry.payload() for entry in outcome.violations]
    return summary


def _prepare_schemes(
    request: CalculationRequest,
) -> tuple[dict[uuid.UUID, PreparedScheme], dict[uuid.UUID, FormulaError]]:
    catalog = request.config.catalog
    prepared: dict[uuid.UUID, PreparedScheme] = {}
    errors: dict[uuid.UUID, FormulaError] = {}
    for scheme_id in sorted(
        {employee.calc_scheme_id for employee in request.employees}, key=str
    ):
        scheme = request.config.schemes.get(scheme_id)
        if scheme is None:
            raise CalculationContractError(f"scheme {scheme_id} is not in the contract")
        try:
            prepared[scheme_id] = prepare_scheme(catalog, scheme.overrides)
        except FormulaError as error:
            errors[scheme_id] = error
    return prepared, errors


def _check_deadline(deadline_at: float | None) -> None:
    if deadline_at is not None and time.monotonic() >= deadline_at:
        raise CalculationTimeout("calculation batch deadline exceeded")


def _evaluate_employee(
    request: CalculationRequest,
    *,
    employee: EmployeeContract,
    position: PositionContract,
    prepared: PreparedScheme,
    catalog: FieldCatalog,
    field_ids: Mapping[str, uuid.UUID],
) -> EmployeeResult | FormulaError | tuple[ViolationEntry, ...]:
    inputs = _evaluation_inputs(
        request.inputs, request.attendance, employee, position, catalog
    )
    params = dict(position.workday.params())
    params.update(request.config.global_params)
    evaluation = evaluate_prepared_partial(prepared, inputs=inputs, params=params)

    if evaluation.error is not None:
        return evaluation.error
    missing = _missing_source_value(evaluation, catalog)
    if missing is not None:
        return missing
    if evaluation.violations:
        return tuple(
            _violation_entry(employee, violation) for violation in evaluation.violations
        )
    return _employee_result(request, employee, evaluation, catalog, field_ids)


def _evaluation_inputs(
    inputs: InputContract,
    attendance: AttendanceContract,
    employee: EmployeeContract,
    position: PositionContract,
    catalog: FieldCatalog,
) -> dict[str, Decimal]:
    values: dict[str, Decimal] = dict(position.composition.amounts)
    values.update(attendance.employee_values(employee.employee_id).inputs())
    monthly = inputs.values.get(employee.employee_id, {})
    for field in catalog.fields:
        if (
            not field.is_active
            or field.calc_mode is not SalaryFieldCalcMode.IMPORT
            or field.source_key is None
        ):
            continue
        if field.field_key in ATTENDANCE_FIELD_KEYS:
            continue
        monthly_value = monthly.get(field.field_key)
        if monthly_value is None:
            values.setdefault(field.source_key, Decimal("0.00"))
        else:
            values[field.source_key] = monthly_value.value
    return values


def _missing_source_value(
    evaluation: SchemeEvaluation, catalog: FieldCatalog
) -> FormulaError | None:
    for field in catalog.fields:
        if not field.is_active:
            continue
        result = evaluation.fields.get(field.field_key)
        if result is None or result.value is None:
            reference = field.source_key or field.field_key
            return FormulaError(
                FormulaErrorCode.MISSING_VALUE,
                field_key=field.field_key,
                message=f"字段 {field.label} 缺少来源值 {reference}",
                params={"reference": reference},
            )
    return None


def _employee_result(
    request: CalculationRequest,
    employee: EmployeeContract,
    evaluation: SchemeEvaluation,
    catalog: FieldCatalog,
    field_ids: Mapping[str, uuid.UUID],
) -> EmployeeResult:
    monthly = request.inputs.values.get(employee.employee_id, {})
    fields: list[FieldResult] = []
    for field in catalog.fields:
        if not field.is_active:
            continue
        result = evaluation.fields[field.field_key]
        assert result.value is not None
        fields.append(
            FieldResult(
                field_def_id=field_ids[field.field_key],
                field_key=field.field_key,
                label=field.label,
                category=field.category,
                calc_mode=field.calc_mode,
                source=_result_source(field, monthly.get(field.field_key)),
                value=result.value,
                formula=result.formula,
            )
        )
    return EmployeeResult(
        employee=employee,
        fields=tuple(fields),
        attendance_source=request.attendance.source_payload(employee.employee_id),
    )


def _result_source(
    field: FieldMeta, monthly_value: InputValueContract | None
) -> PayrollResultSource:
    if field.calc_mode is SalaryFieldCalcMode.PLAN:
        return PayrollResultSource.PLAN
    if field.calc_mode is SalaryFieldCalcMode.FIXED:
        return PayrollResultSource.FIXED
    if field.calc_mode is SalaryFieldCalcMode.FORMULA:
        return PayrollResultSource.FORMULA
    if field.field_key in ATTENDANCE_FIELD_KEYS or monthly_value is None:
        return PayrollResultSource.IMPORT
    return PayrollResultSource(monthly_value.source.value)


def _formula_entry(
    employee: EmployeeContract, error: FormulaError
) -> FormulaErrorEntry:
    return FormulaErrorEntry(
        error=error,
        employee_id=employee.employee_id,
        employee_no=employee.employee_no,
        employee_name=employee.employee_name,
    )


def _violation_entry(
    employee: EmployeeContract, violation: ConsistencyViolation
) -> ViolationEntry:
    return ViolationEntry(
        employee_id=employee.employee_id,
        employee_no=employee.employee_no,
        employee_name=employee.employee_name,
        check=violation.check,
        expected=violation.expected,
        actual=violation.actual,
    )


def _negative_totals(result: EmployeeResult) -> tuple[str, ...]:
    values = result.values()
    return tuple(
        key
        for key in NEGATIVE_TOTAL_KEYS
        if values.get(key) is not None and values[key] < 0
    )


def _totals(results: tuple[EmployeeResult, ...]) -> dict[str, Decimal]:
    totals = dict.fromkeys(TOTAL_FIELD_KEYS, Decimal("0.00"))
    for result in results:
        values = result.values()
        for key in TOTAL_FIELD_KEYS:
            value = values.get(key)
            if value is not None:
                totals[key] += value
    return totals
