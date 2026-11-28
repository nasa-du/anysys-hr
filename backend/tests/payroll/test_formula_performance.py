"""Formula evaluation throughput for the 500 employee x 40 field gate."""

import time
from decimal import Decimal

import pytest

from app.enums import SalaryFieldCalcMode, SalaryFieldCategory
from app.services.payroll.formula import (
    FieldCatalog,
    FieldMeta,
    evaluate_prepared,
    prepare_scheme,
)
from tests.payroll.golden_fixtures import base_fields, base_params

EMPLOYEES = 500
BUDGET_SECONDS = 2.0


def _catalog() -> FieldCatalog:
    fields = list(base_fields().values())
    for index in range(8):
        fields.append(
            FieldMeta(
                field_key=f"extra_{index}",
                label=f"扩展字段{index}",
                category=SalaryFieldCategory.REFERENCE,
                calc_mode=SalaryFieldCalcMode.FORMULA,
                default_formula="ROUND(base_salary / 1000, 2)",
                display_order=1_000 + index * 10,
            )
        )
    return FieldCatalog(fields=fields, parameter_keys=base_params().keys())


def _inputs() -> dict[str, Decimal]:
    return {
        "base_salary": Decimal("10000.00"),
        "hightemp_subsidy": Decimal("300.00"),
        "performance_salary": Decimal("2000.00"),
        "overtime_pay": Decimal("1000.00"),
        "confidentiality_allowance": Decimal("500.00"),
        "social_subsidy": Decimal("200.00"),
        "noncompete_subsidy": Decimal("0.00"),
        "total_package": Decimal("14000.00"),
        "weekday_full": Decimal("21.0"),
        "weekend_full": Decimal("9.0"),
        "weekday_attended": Decimal("20.0"),
        "weekend_attended": Decimal("8.0"),
        "paid_leave_days": Decimal("1.0"),
        "ot_weekday_hours": Decimal("10.00"),
        "ot_weekend_hours": Decimal("6.00"),
        "ot_holiday_hours": Decimal("0.00"),
        "attendance_deduct": Decimal("-50.00"),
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


def _params() -> dict[str, Decimal]:
    return base_params()


@pytest.mark.performance
def test_five_hundred_employees_by_forty_fields_within_budget() -> None:
    prepared = prepare_scheme(_catalog(), {})
    inputs = _inputs()
    params = _params()

    started = time.perf_counter()
    for index in range(EMPLOYEES):
        base_pay = (Decimal("3000.00") + Decimal(index % 20)).quantize(Decimal("0.01"))
        evaluate_prepared(
            prepared,
            inputs={**inputs, "base_salary": (base_pay * 21) / 20},
            params=params,
        )
    elapsed = time.perf_counter() - started

    assert elapsed < BUDGET_SECONDS, f"{EMPLOYEES}x40 evaluation took {elapsed:.3f}s"
