"""Frozen contract inputs and outputs for the payroll calculation kernel.

The kernel consumes these dataclasses only. They are plain stdlib data: no
ORM rows, sessions, FastAPI schemas, or lazy loaders. The database adapter
builds them from persisted configuration, monthly inputs, and the attendance
read contract, and later persists the outcome.

Snapshot helpers serialize the same contracts to the JSON documents stored on
``payroll_calc_run``; a historical month reloads its last successful run's
configuration snapshot through ``ConfigContract.from_snapshot``.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from app.enums import (
    PayrollResultSource,
    SalaryFieldCalcMode,
    SalaryFieldCategory,
)
from app.services.payroll.errors import PayrollErrorCode
from app.services.payroll.formula.catalog import (
    COMPOSITION_INPUT_KEYS,
    WORKDAY_PARAMETER_KEYS,
    FieldCatalog,
    FieldMeta,
)
from app.services.payroll.formula.errors import FormulaError

CONFIG_SNAPSHOT_VERSION = 1
ATTENDANCE_SOURCE_SCHEMA_VERSION = 1

COMPOSITION_AMOUNT_KEYS: tuple[str, ...] = tuple(sorted(COMPOSITION_INPUT_KEYS))
WORKDAY_PARAM_KEYS: tuple[str, ...] = tuple(sorted(WORKDAY_PARAMETER_KEYS))


def decimal_text(value: Decimal) -> str:
    """Serialize a Decimal without scientific notation or implicit rounding."""
    return format(value, "f")


def decimal_value(value: Any) -> Decimal:
    """Parse a snapshot value; snapshots always store decimal strings."""
    if isinstance(value, Decimal):
        return value
    return Decimal(str(value))


def _uuid_value(value: Any) -> uuid.UUID:
    return value if isinstance(value, uuid.UUID) else uuid.UUID(str(value))


def _text(value: Any) -> str:
    return str(value)


def _optional_text(value: Any) -> str | None:
    return None if value is None else str(value)


@dataclass(frozen=True, slots=True)
class PathNode:
    id: uuid.UUID
    code: str
    name: str

    def payload(self) -> dict[str, str]:
        return {"id": str(self.id), "code": self.code, "name": self.name}


def path_payload(nodes: tuple[PathNode, ...]) -> list[dict[str, str]]:
    return [node.payload() for node in nodes]


@dataclass(frozen=True, slots=True)
class WorkdayContract:
    id: uuid.UUID
    workday_code: str
    workday_name: str
    is_active: bool
    avg_pay_days: Decimal
    work_hours: Decimal
    ot_mult_weekday: Decimal
    ot_mult_weekend: Decimal
    ot_mult_holiday: Decimal
    min_wage: Decimal

    def params(self) -> dict[str, Decimal]:
        return {
            "avg_pay_days": self.avg_pay_days,
            "work_hours": self.work_hours,
            "ot_mult_weekday": self.ot_mult_weekday,
            "ot_mult_weekend": self.ot_mult_weekend,
            "ot_mult_holiday": self.ot_mult_holiday,
            "min_wage": self.min_wage,
        }

    def payload(self) -> dict[str, Any]:
        return {
            "id": str(self.id),
            "workday_code": self.workday_code,
            "workday_name": self.workday_name,
            "is_active": self.is_active,
            **{key: decimal_text(value) for key, value in self.params().items()},
        }

    @classmethod
    def from_payload(cls, raw: Mapping[str, Any]) -> WorkdayContract:
        return cls(
            id=_uuid_value(raw["id"]),
            workday_code=_text(raw["workday_code"]),
            workday_name=_text(raw["workday_name"]),
            is_active=bool(raw["is_active"]),
            **{key: decimal_value(raw[key]) for key in WORKDAY_PARAM_KEYS},
        )


@dataclass(frozen=True, slots=True)
class CompositionContract:
    id: uuid.UUID
    comp_code: str
    comp_name: str
    version_no: int
    is_active: bool
    amounts: Mapping[str, Decimal]

    def payload(self) -> dict[str, Any]:
        return {
            "id": str(self.id),
            "comp_code": self.comp_code,
            "comp_name": self.comp_name,
            "version_no": self.version_no,
            "is_active": self.is_active,
            "amounts": {
                key: decimal_text(self.amounts[key]) for key in COMPOSITION_AMOUNT_KEYS
            },
        }

    @classmethod
    def from_payload(cls, raw: Mapping[str, Any]) -> CompositionContract:
        amounts = raw["amounts"]
        return cls(
            id=_uuid_value(raw["id"]),
            comp_code=_text(raw["comp_code"]),
            comp_name=_text(raw["comp_name"]),
            version_no=int(raw["version_no"]),
            is_active=bool(raw["is_active"]),
            amounts={
                key: decimal_value(amounts[key]) for key in COMPOSITION_AMOUNT_KEYS
            },
        )


@dataclass(frozen=True, slots=True)
class SchemeContract:
    id: uuid.UUID
    calc_code: str
    calc_name: str
    is_active: bool
    overrides: Mapping[str, str]
    effective_formulas: Mapping[str, str]
    formula_hash: str

    def payload(self) -> dict[str, Any]:
        return {
            "id": str(self.id),
            "calc_code": self.calc_code,
            "calc_name": self.calc_name,
            "is_active": self.is_active,
            "overrides": dict(self.overrides),
            "effective_formulas": dict(self.effective_formulas),
            "formula_hash": self.formula_hash,
        }

    @classmethod
    def from_payload(cls, raw: Mapping[str, Any]) -> SchemeContract:
        return cls(
            id=_uuid_value(raw["id"]),
            calc_code=_text(raw["calc_code"]),
            calc_name=_text(raw["calc_name"]),
            is_active=bool(raw["is_active"]),
            overrides={key: _text(value) for key, value in raw["overrides"].items()},
            effective_formulas={
                key: _text(value) for key, value in raw["effective_formulas"].items()
            },
            formula_hash=_text(raw.get("formula_hash", "")),
        )


@dataclass(frozen=True, slots=True)
class PositionContract:
    id: uuid.UUID
    position_code: str
    position_name: str
    calc_scheme_id: uuid.UUID
    workday_param_id: uuid.UUID
    workday: WorkdayContract
    composition: CompositionContract

    def payload(self) -> dict[str, Any]:
        return {
            "id": str(self.id),
            "position_code": self.position_code,
            "position_name": self.position_name,
            "calc_scheme_id": str(self.calc_scheme_id),
            "workday_param_id": str(self.workday_param_id),
            "workday": self.workday.payload(),
            "composition": self.composition.payload(),
        }

    @classmethod
    def from_payload(cls, raw: Mapping[str, Any]) -> PositionContract:
        return cls(
            id=_uuid_value(raw["id"]),
            position_code=_text(raw["position_code"]),
            position_name=_text(raw["position_name"]),
            calc_scheme_id=_uuid_value(raw["calc_scheme_id"]),
            workday_param_id=_uuid_value(raw["workday_param_id"]),
            workday=WorkdayContract.from_payload(raw["workday"]),
            composition=CompositionContract.from_payload(raw["composition"]),
        )


@dataclass(frozen=True, slots=True)
class ConfigField:
    field_def_id: uuid.UUID
    meta: FieldMeta


@dataclass(frozen=True, slots=True)
class ConfigContract:
    """The effective configuration resolved for one calculation run."""

    schema_version: int
    engine_version: str
    config_revision_vector: Mapping[str, Mapping[str, int]]
    catalog: FieldCatalog
    fields: tuple[ConfigField, ...]
    global_params: Mapping[str, Decimal]
    schemes: Mapping[uuid.UUID, SchemeContract]
    positions: Mapping[uuid.UUID, PositionContract]

    def field_def_ids(self) -> dict[str, uuid.UUID]:
        return {field.meta.field_key: field.field_def_id for field in self.fields}

    def to_snapshot(self) -> dict[str, Any]:
        return {
            "schema_version": self.schema_version,
            "engine_version": self.engine_version,
            "config_revision_vector": {
                entity: dict(sorted(ids.items()))
                for entity, ids in sorted(self.config_revision_vector.items())
            },
            "parameter_keys": sorted(self.catalog.parameter_keys),
            "field_defs": [
                {
                    "id": str(field.field_def_id),
                    "field_key": field.meta.field_key,
                    "label": field.meta.label,
                    "category": field.meta.category.value,
                    "calc_mode": field.meta.calc_mode.value,
                    "source_key": field.meta.source_key,
                    "default_formula": field.meta.default_formula,
                    "fixed_value": (
                        decimal_text(field.meta.fixed_value)
                        if field.meta.fixed_value is not None
                        else None
                    ),
                    "display_order": field.meta.display_order,
                    "visible": field.meta.visible,
                    "is_system": field.meta.is_system,
                    "is_active": field.meta.is_active,
                }
                for field in self.fields
            ],
            "global_params": {
                key: decimal_text(value)
                for key, value in sorted(self.global_params.items())
            },
            "schemes": {
                str(scheme_id): scheme.payload()
                for scheme_id, scheme in sorted(
                    self.schemes.items(), key=lambda item: str(item[0])
                )
            },
            "positions": {
                str(position_id): position.payload()
                for position_id, position in sorted(
                    self.positions.items(), key=lambda item: str(item[0])
                )
            },
        }

    @classmethod
    def from_snapshot(cls, raw: Mapping[str, Any]) -> ConfigContract:
        fields = tuple(
            ConfigField(
                field_def_id=_uuid_value(item["id"]),
                meta=FieldMeta(
                    field_key=_text(item["field_key"]),
                    label=_text(item["label"]),
                    category=SalaryFieldCategory(item["category"]),
                    calc_mode=SalaryFieldCalcMode(item["calc_mode"]),
                    source_key=_optional_text(item.get("source_key")),
                    default_formula=_optional_text(item.get("default_formula")),
                    fixed_value=(
                        decimal_value(item["fixed_value"])
                        if item.get("fixed_value") is not None
                        else None
                    ),
                    display_order=int(item.get("display_order", 0)),
                    visible=bool(item.get("visible", True)),
                    is_system=bool(item.get("is_system", False)),
                    is_active=bool(item.get("is_active", True)),
                ),
            )
            for item in raw["field_defs"]
        )
        catalog = FieldCatalog(
            fields=(field.meta for field in fields),
            parameter_keys=(_text(key) for key in raw.get("parameter_keys", ())),
        )
        return cls(
            schema_version=int(raw["schema_version"]),
            engine_version=_text(raw["engine_version"]),
            config_revision_vector={
                _text(entity): {
                    _text(entity_id): int(value) for entity_id, value in ids.items()
                }
                for entity, ids in raw["config_revision_vector"].items()
            },
            catalog=catalog,
            fields=fields,
            global_params={
                _text(key): decimal_value(value)
                for key, value in raw["global_params"].items()
            },
            schemes={
                _uuid_value(scheme_id): SchemeContract.from_payload(payload)
                for scheme_id, payload in raw["schemes"].items()
            },
            positions={
                _uuid_value(position_id): PositionContract.from_payload(payload)
                for position_id, payload in raw["positions"].items()
            },
        )


@dataclass(frozen=True, slots=True)
class InputValueContract:
    value: Decimal
    source: PayrollResultSource
    source_batch_id: uuid.UUID | None = None

    def payload(self) -> dict[str, Any]:
        return {
            "value": decimal_text(self.value),
            "source": self.source.value,
            "source_batch_id": (
                str(self.source_batch_id) if self.source_batch_id is not None else None
            ),
        }

    @classmethod
    def from_payload(cls, raw: Mapping[str, Any]) -> InputValueContract:
        batch_id = raw.get("source_batch_id")
        return cls(
            value=decimal_value(raw["value"]),
            source=PayrollResultSource(raw["source"]),
            source_batch_id=_uuid_value(batch_id) if batch_id is not None else None,
        )


@dataclass(frozen=True, slots=True)
class InputContract:
    """Current-state monthly input values frozen at run start."""

    input_version: int
    employee_ids: tuple[uuid.UUID, ...]
    values: Mapping[uuid.UUID, Mapping[str, InputValueContract]]
    out_of_scope_employee_ids: tuple[uuid.UUID, ...] = ()

    def to_snapshot(self) -> dict[str, Any]:
        return {
            "input_version": self.input_version,
            "employee_ids": [str(employee_id) for employee_id in self.employee_ids],
            "values": {
                str(employee_id): {
                    field_key: value.payload()
                    for field_key, value in sorted(
                        self.values.get(employee_id, {}).items()
                    )
                }
                for employee_id in self.employee_ids
            },
        }

    @classmethod
    def from_snapshot(cls, raw: Mapping[str, Any]) -> InputContract:
        employee_ids = tuple(
            _uuid_value(employee_id) for employee_id in raw["employee_ids"]
        )
        return cls(
            input_version=int(raw["input_version"]),
            employee_ids=employee_ids,
            values={
                _uuid_value(employee_id): {
                    _text(field_key): InputValueContract.from_payload(value)
                    for field_key, value in fields.items()
                }
                for employee_id, fields in raw["values"].items()
            },
        )


@dataclass(frozen=True, slots=True)
class AttendanceValues:
    weekday_full: Decimal
    weekend_full: Decimal
    weekday_attended: Decimal
    weekend_attended: Decimal
    paid_leave_days: Decimal
    ot_weekday_hours: Decimal
    ot_weekend_hours: Decimal
    ot_holiday_hours: Decimal
    attendance_deduct: Decimal

    def inputs(self) -> dict[str, Decimal]:
        return {
            "weekday_full": self.weekday_full,
            "weekend_full": self.weekend_full,
            "weekday_attended": self.weekday_attended,
            "weekend_attended": self.weekend_attended,
            "paid_leave_days": self.paid_leave_days,
            "ot_weekday_hours": self.ot_weekday_hours,
            "ot_weekend_hours": self.ot_weekend_hours,
            "ot_holiday_hours": self.ot_holiday_hours,
            "attendance_deduct": self.attendance_deduct,
        }

    def payload(self) -> dict[str, str]:
        return {key: decimal_text(value) for key, value in self.inputs().items()}


@dataclass(frozen=True, slots=True)
class AttendanceContract:
    """The locked attendance month frozen at run start."""

    attendance_month_id: uuid.UUID
    attendance_snapshot_id: uuid.UUID
    attendance_snapshot_version: int
    attendance_calc_run_id: uuid.UUID
    calc_version: str
    rules_version: str
    locked_at: datetime
    employees: Mapping[uuid.UUID, AttendanceValues]

    def employee_values(self, employee_id: uuid.UUID) -> AttendanceValues:
        return self.employees[employee_id]

    def source_payload(self, employee_id: uuid.UUID) -> dict[str, Any]:
        return {
            "schema_version": ATTENDANCE_SOURCE_SCHEMA_VERSION,
            "attendance_month_id": str(self.attendance_month_id),
            "attendance_snapshot_id": str(self.attendance_snapshot_id),
            "attendance_snapshot_version": self.attendance_snapshot_version,
            "attendance_calc_run_id": str(self.attendance_calc_run_id),
            "calc_version": self.calc_version,
            "rules_version": self.rules_version,
            "locked_at": self.locked_at.isoformat(),
            "values": self.employee_values(employee_id).payload(),
        }


@dataclass(frozen=True, slots=True)
class EmployeeContract:
    """One in-scope employee and the attribution frozen at calculation time."""

    employee_id: uuid.UUID
    employee_no: str
    employee_name: str
    dept_id: uuid.UUID
    dept_code: str
    dept_name: str
    dept_path: tuple[PathNode, ...]
    position_id: uuid.UUID
    position_code: str
    position_name: str
    cost_org_id: uuid.UUID | None
    cost_org_code: str | None
    cost_org_name: str | None
    cost_org_path: tuple[PathNode, ...]
    calc_scheme_id: uuid.UUID


@dataclass(frozen=True, slots=True)
class CalculationRequest:
    company_id: uuid.UUID
    month: date
    employees: tuple[EmployeeContract, ...]
    config: ConfigContract
    inputs: InputContract
    attendance: AttendanceContract
    config_stale: bool = False
    deadline_at: float | None = None
    max_entries: int = 100


@dataclass(frozen=True, slots=True)
class WarningEntry:
    code: str
    message: str
    employee_id: uuid.UUID | None = None
    employee_no: str | None = None
    employee_name: str | None = None
    field_key: str | None = None
    field_keys: tuple[str, ...] = ()
    calc_scheme_id: uuid.UUID | None = None

    def payload(self) -> dict[str, Any]:
        return {
            "code": self.code,
            "message": self.message,
            "employee_id": (
                str(self.employee_id) if self.employee_id is not None else None
            ),
            "employee_no": self.employee_no,
            "employee_name": self.employee_name,
            "field_key": self.field_key,
            "field_keys": list(self.field_keys),
            "calc_scheme_id": (
                str(self.calc_scheme_id) if self.calc_scheme_id is not None else None
            ),
        }


@dataclass(frozen=True, slots=True)
class FormulaErrorEntry:
    error: FormulaError
    employee_id: uuid.UUID | None = None
    employee_no: str | None = None
    employee_name: str | None = None

    def payload(self) -> dict[str, Any]:
        params = dict(self.error.params)
        if self.employee_id is not None:
            params.setdefault("employee_id", str(self.employee_id))
        if self.employee_no is not None:
            params.setdefault("employee_no", self.employee_no)
        if self.employee_name is not None:
            params.setdefault("employee_name", self.employee_name)
        return {
            "employee_id": (
                str(self.employee_id) if self.employee_id is not None else None
            ),
            "employee_no": self.employee_no,
            "employee_name": self.employee_name,
            "code": self.error.code.value,
            "message": self.error.message,
            "field_key": self.error.field_key,
            "position": self.error.position,
            "params": params or None,
        }


@dataclass(frozen=True, slots=True)
class ViolationEntry:
    employee_id: uuid.UUID
    employee_no: str
    employee_name: str
    check: str
    expected: Decimal
    actual: Decimal

    def payload(self) -> dict[str, Any]:
        return {
            "employee_id": str(self.employee_id),
            "employee_no": self.employee_no,
            "employee_name": self.employee_name,
            "field_key": self.check,
            "check": self.check,
            "expected": decimal_text(self.expected),
            "actual": decimal_text(self.actual),
        }


@dataclass(frozen=True, slots=True)
class FieldResult:
    field_def_id: uuid.UUID
    field_key: str
    label: str
    category: SalaryFieldCategory
    calc_mode: SalaryFieldCalcMode
    source: PayrollResultSource
    value: Decimal
    formula: str | None


@dataclass(frozen=True, slots=True)
class EmployeeResult:
    employee: EmployeeContract
    fields: tuple[FieldResult, ...]
    attendance_source: Mapping[str, Any]

    def values(self) -> dict[str, Decimal]:
        return {field.field_key: field.value for field in self.fields}


@dataclass(frozen=True, slots=True)
class CalculationOutcome:
    success: bool
    results: tuple[EmployeeResult, ...]
    employee_count: int
    totals: Mapping[str, Decimal]
    negative_net_count: int
    warnings: tuple[WarningEntry, ...]
    warning_count: int
    warning_counts: Mapping[str, int]
    formula_errors: tuple[FormulaErrorEntry, ...]
    formula_error_count: int
    violations: tuple[ViolationEntry, ...]
    violation_count: int
    elapsed_seconds: float
    error_code: PayrollErrorCode | None
