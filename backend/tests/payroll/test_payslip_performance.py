"""Single payslip render performance gate (spec 10.9 and 18.9).

The PDF budget is under one second. This measures the full HTML + WeasyPrint
path with a realistic 31-row document using the vendored Noto Sans SC fonts;
database reads are milliseconds beside the renderer.
"""

from __future__ import annotations

import time
from decimal import Decimal

import pytest

from app.enums import SalaryFieldCategory
from app.services.payroll.payslips import (
    PayslipField,
    PayslipGroup,
    PayslipSummaryCell,
    PayslipView,
    render_payslip_html,
    render_payslip_pdf,
)

BUDGET_SECONDS = 1.0
ITERATIONS = 20


def _group(
    category: SalaryFieldCategory, label: str, keys: list[tuple[str, str]]
) -> PayslipGroup:
    return PayslipGroup(
        category=category,
        label=label,
        fields=[
            PayslipField(
                field_key=field_key,
                label=field_label,
                value=f"{Decimal(index * 137) / 100:,.2f}",
                format="money",
            )
            for index, (field_key, field_label) in enumerate(keys, start=1)
        ],
        subtotal=PayslipField(
            field_key=f"{category.value}_sum",
            label=f"{label}小计",
            value="12,345.67",
            format="money",
        ),
        subtotal_label=f"{label}小计",
    )


def _view() -> PayslipView:
    return PayslipView(
        mode="preview",
        company_name="华信建设有限公司",
        month_label="2026-09",
        employee_name="张三",
        employee_no="E0001",
        dept_name="生产部一车间",
        position_name="操作工",
        month_status_label="已核算",
        payment_date=None,
        needs_recalc=False,
        latest_run_failed=False,
        groups=[
            _group(
                SalaryFieldCategory.EARNING,
                "计薪项",
                [(f"earning_{index}", f"计薪项目{index}") for index in range(7)],
            ),
            _group(
                SalaryFieldCategory.ADDON,
                "加减项",
                [(f"addon_{index}", f"加减项目{index}") for index in range(9)],
            ),
            _group(
                SalaryFieldCategory.DEDUCTION,
                "代扣项",
                [(f"deduction_{index}", f"代扣项目{index}") for index in range(3)],
            ),
            _group(
                SalaryFieldCategory.REFERENCE,
                "参考项",
                [(f"reference_{index}", f"参考项目{index}") for index in range(9)],
            ),
        ],
        summary=[
            PayslipSummaryCell(field_key=field_key, label=label, value="12,345.67")
            for field_key, label in (
                ("gross", "应发工资"),
                ("social_this", "本期社保"),
                ("tax", "本期个税"),
                ("net", "实发工资"),
            )
        ],
        generated_at="2026-10-05 10:00:00",
    )


@pytest.mark.performance
def test_single_payslip_pdf_within_budget() -> None:
    html = render_payslip_html(_view())
    durations: list[float] = []
    for _ in range(ITERATIONS):
        started = time.perf_counter()
        content, page_count = render_payslip_pdf(html)
        durations.append(time.perf_counter() - started)
        assert page_count == 1
        assert content.startswith(b"%PDF-")

    p95 = sorted(durations)[max(0, int(len(durations) * 0.95) - 1)]
    assert p95 < BUDGET_SECONDS
