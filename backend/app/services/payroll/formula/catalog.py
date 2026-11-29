"""Static formula vocabulary and the per-run field catalog.

The catalog is the only source of names a formula may reference: field
definitions (including inactive ones, so the validator can explain them),
composition inputs, and the parameter keys supplied by the caller. Nothing
here touches the database.
"""

from collections.abc import Iterable
from dataclasses import dataclass
from decimal import Decimal
from typing import Literal

from app.enums import SalaryFieldCalcMode, SalaryFieldCategory

FieldFormat = Literal["money", "days", "hours", "number"]

INTEGER_LITERAL_MAX_DIGITS = 30
MAX_EXPRESSION_LENGTH = 2_000
MAX_TOKENS = 500
MAX_NESTING_DEPTH = 100
MAX_EVALUATION_STEPS = 20_000
ROUND_DIGITS_MIN = -10
ROUND_DIGITS_MAX = 10
DECIMAL_PRECISION = 28
DECIMAL_EXPONENT_LIMIT = 100

COMPOSITION_INPUT_KEYS = frozenset(
    {
        "base_salary",
        "hightemp_subsidy",
        "performance_salary",
        "overtime_pay",
        "confidentiality_allowance",
        "social_subsidy",
        "noncompete_subsidy",
        "total_package",
    }
)

WORKDAY_PARAMETER_KEYS = frozenset(
    {
        "avg_pay_days",
        "work_hours",
        "ot_mult_weekday",
        "ot_mult_weekend",
        "ot_mult_holiday",
        "min_wage",
    }
)

COMPOSITION_INPUT_LABELS: dict[str, str] = {
    "base_salary": "基本工资",
    "hightemp_subsidy": "高温补贴",
    "performance_salary": "绩效工资",
    "overtime_pay": "加班费",
    "confidentiality_allowance": "保密津贴",
    "social_subsidy": "社保补贴",
    "noncompete_subsidy": "竞业补贴",
    "total_package": "总包",
}

WORKDAY_PARAMETER_LABELS: dict[str, str] = {
    "avg_pay_days": "月平均计薪天数",
    "work_hours": "日工作小时数",
    "ot_mult_weekday": "工作日加班倍数",
    "ot_mult_weekend": "周末加班倍数",
    "ot_mult_holiday": "节假日加班倍数",
    "min_wage": "最低工资标准",
}

MONETARY_CATEGORIES = frozenset(
    {
        SalaryFieldCategory.EARNING,
        SalaryFieldCategory.ADDON,
        SalaryFieldCategory.DEDUCTION,
        SalaryFieldCategory.TOTAL,
    }
)

DAY_FIELD_KEYS = frozenset(
    {
        "weekday_full",
        "weekend_full",
        "weekday_attended",
        "weekend_attended",
        "paid_leave_days",
    }
)

_HOUR_FIELD_KEYS = frozenset(
    {"ot_weekday_hours", "ot_weekend_hours", "ot_holiday_hours"}
)

# The nine attendance-owned values payroll reads from a locked month summary.
# The import column registry, calculation contracts, and kernel share this one
# vocabulary; attendance never imports payroll code.
ATTENDANCE_FIELD_KEYS: tuple[str, ...] = (
    "weekday_full",
    "weekend_full",
    "weekday_attended",
    "weekend_attended",
    "paid_leave_days",
    "ot_weekday_hours",
    "ot_weekend_hours",
    "ot_holiday_hours",
    "attendance_deduct",
)


@dataclass(frozen=True, slots=True)
class FunctionSpec:
    name: str
    min_args: int
    max_args: int | None
    description: str


FUNCTIONS: dict[str, FunctionSpec] = {
    "if": FunctionSpec(
        "IF", 3, 3, "条件成立返回第二个参数，否则返回第三个参数（惰性求值）"
    ),
    "round": FunctionSpec("ROUND", 2, 2, "按指定小数位数四舍五入（ROUND_HALF_UP）"),
    "sum": FunctionSpec("SUM", 1, None, "求和"),
    "min": FunctionSpec("MIN", 1, None, "取最小值"),
    "max": FunctionSpec("MAX", 1, None, "取最大值"),
    "abs": FunctionSpec("ABS", 1, 1, "取绝对值"),
}

FUNCTION_NAMES = frozenset(FUNCTIONS)
RESERVED_FUNCTION_KEYS = FUNCTION_NAMES


@dataclass(frozen=True, slots=True)
class FieldMeta:
    """One field definition as the engine sees it."""

    field_key: str
    label: str
    category: SalaryFieldCategory
    calc_mode: SalaryFieldCalcMode
    source_key: str | None = None
    default_formula: str | None = None
    fixed_value: Decimal | None = None
    display_order: int = 0
    visible: bool = True
    is_system: bool = False
    is_active: bool = True

    @property
    def is_money(self) -> bool:
        return self.category in MONETARY_CATEGORIES


class FieldCatalog:
    """Field definitions and referenceable parameter keys for one run."""

    def __init__(
        self,
        *,
        fields: Iterable[FieldMeta],
        parameter_keys: Iterable[str] = (),
    ) -> None:
        ordered = sorted(fields, key=lambda item: (item.display_order, item.field_key))
        self.fields: tuple[FieldMeta, ...] = tuple(ordered)
        self.fields_by_key: dict[str, FieldMeta] = {}
        for field in self.fields:
            if field.field_key in self.fields_by_key:
                raise ValueError(f"duplicate field key: {field.field_key}")
            self.fields_by_key[field.field_key] = field
        self.parameter_keys = frozenset(parameter_keys)

    def formula_fields(self) -> tuple[FieldMeta, ...]:
        return tuple(
            field
            for field in self.fields
            if field.calc_mode is SalaryFieldCalcMode.FORMULA
        )


def field_format(field_key: str, category: SalaryFieldCategory) -> FieldFormat:
    """Derive the display format used by lists, payslips, and exports."""
    if category in MONETARY_CATEGORIES:
        return "money"
    if field_key in DAY_FIELD_KEYS:
        return "days"
    if field_key in _HOUR_FIELD_KEYS:
        return "hours"
    return "number"


def is_reserved_key(field_key: str, *, parameter_keys: Iterable[str]) -> bool:
    return (
        field_key.lower() in RESERVED_FUNCTION_KEYS
        or field_key in COMPOSITION_INPUT_KEYS
        or field_key in frozenset(parameter_keys)
    )
