"""Calculation kernel throughput gate (spec 18.5).

500 employees x 40 fields must evaluate within two seconds. The contracts are
pure and reused across employees, matching one company run where every
employee shares an assembly.
"""

import time
import uuid
from dataclasses import replace
from decimal import Decimal

import pytest

from app.enums import SalaryFieldCalcMode, SalaryFieldCategory
from app.services.payroll.calc.contracts import ConfigField
from app.services.payroll.calc.kernel import run_calculation
from app.services.payroll.formula import FieldCatalog, FieldMeta
from tests.payroll.golden_fixtures import GOLDEN_DIR, load_json
from tests.payroll.test_calc_kernel import build_request

EMPLOYEES = 500
BUDGET_SECONDS = 2.0


@pytest.mark.performance
def test_five_hundred_employees_by_forty_fields_within_budget() -> None:
    case = load_json(GOLDEN_DIR / "cases" / "case-01-default-formulas.json")
    base = build_request(case)
    extras = tuple(
        ConfigField(
            field_def_id=uuid.uuid7(),
            meta=FieldMeta(
                field_key=f"extra_{index}",
                label=f"扩展字段{index}",
                category=SalaryFieldCategory.REFERENCE,
                calc_mode=SalaryFieldCalcMode.FORMULA,
                default_formula="ROUND(base_salary / 1000, 2)",
                display_order=1_000 + index * 10,
            ),
        )
        for index in range(8)
    )
    catalog = FieldCatalog(
        fields=[field.meta for field in base.config.fields]
        + [field.meta for field in extras],
        parameter_keys=base.config.catalog.parameter_keys,
    )
    config = replace(base.config, catalog=catalog, fields=base.config.fields + extras)
    request = replace(
        base,
        employees=base.employees * EMPLOYEES,
        config=config,
    )

    started = time.perf_counter()
    outcome = run_calculation(request)
    elapsed = time.perf_counter() - started

    assert outcome.success
    assert len(outcome.results) == EMPLOYEES
    assert len(outcome.results[0].fields) == 40
    assert outcome.results[0].values()["extra_7"] == Decimal("10.00")
    assert elapsed < BUDGET_SECONDS, (
        f"{EMPLOYEES}x40 kernel evaluation took {elapsed:.3f}s"
    )
