"""Batch export render performance gates (spec 10.9 and 18.9).

The contract's CI gate renders 500-employee ZIP and merged PDFs: ZIP within
60 seconds and merged within 120 seconds. Both use the production HTML and
WeasyPrint paths with a realistic 21-row payslip; 1,000 employees remain a
benchmark only. The ZIP gate also exercises four render processes, atomic
artifact assembly, and per-employee progress commits.
"""

from __future__ import annotations

import time
import uuid
import zipfile
from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path

import pytest
from sqlmodel import Session

from app.enums import PayrollExportStatus, SalaryFieldCategory
from app.models import PayrollExport, get_datetime_utc
from app.services.payroll import payslips as payslip_service
from app.services.payroll.exports import ExportCandidate
from app.worker import main as worker
from tests.utils.payroll_factories import create_payroll_export

EMPLOYEES = 500
MONTH = date(2026, 9, 1)
ZIP_BUDGET_SECONDS = 60.0
MERGED_BUDGET_SECONDS = 120.0


def _group(
    category: SalaryFieldCategory, label: str, count: int
) -> payslip_service.PayslipGroup:
    return payslip_service.PayslipGroup(
        category=category,
        label=label,
        fields=[
            payslip_service.PayslipField(
                field_key=f"{category.value}_{index}",
                label=f"{label}{index}",
                value=f"{Decimal(index * 137) / 100:,.2f}",
                format="money",
            )
            for index in range(count)
        ],
        subtotal=payslip_service.PayslipField(
            field_key=f"{category.value}_sum",
            label=f"{label}小计",
            value="12,345.67",
            format="money",
        ),
        subtotal_label=f"{label}小计",
    )


def _view(index: int) -> payslip_service.PayslipView:
    return payslip_service.PayslipView(
        mode="preview",
        company_name="华信建设有限公司",
        month_label="2026-09",
        employee_name=f"员工{index}",
        employee_no=f"E{index:05d}",
        dept_name="生产部一车间",
        position_name="操作工",
        month_status_label="已核算",
        payment_date=None,
        needs_recalc=False,
        latest_run_failed=False,
        groups=[
            _group(SalaryFieldCategory.EARNING, "计薪项", 7),
            _group(SalaryFieldCategory.ADDON, "加减项", 5),
            _group(SalaryFieldCategory.DEDUCTION, "代扣项", 3),
            _group(SalaryFieldCategory.REFERENCE, "参考项", 6),
        ],
        summary=[
            payslip_service.PayslipSummaryCell(
                field_key=field_key, label=label, value="12,345.67"
            )
            for field_key, label in (
                ("gross", "应发工资"),
                ("social_this", "本期社保"),
                ("tax", "本期个税"),
                ("net", "实发工资"),
            )
        ],
        generated_at="2026-10-05 10:00:00",
    )


def _candidates() -> list[ExportCandidate]:
    return [
        ExportCandidate(
            employee_id=uuid.uuid7(),
            employee_no=f"E{index:05d}",
            employee_name=f"员工{index}",
        )
        for index in range(EMPLOYEES)
    ]


@pytest.mark.performance
def test_five_hundred_employee_zip_within_budget(
    db: Session, tmp_path: Path
) -> None:
    job = create_payroll_export(
        db,
        status=PayrollExportStatus.RUNNING,
        month=MONTH,
        employee_count=EMPLOYEES,
        progress_total=EMPLOYEES,
        started_at=get_datetime_utc(),
    )
    views = [(candidate, _view(index)) for index, candidate in enumerate(_candidates())]
    target = tmp_path / "batch.zip"
    started = time.perf_counter()
    worker._render_zip(
        views,
        job=job,
        tmp_path=target,
        session=db,
        deadline=get_datetime_utc() + timedelta(seconds=MERGED_BUDGET_SECONDS),
    )
    elapsed = time.perf_counter() - started

    assert elapsed < ZIP_BUDGET_SECONDS, f"500-employee ZIP took {elapsed:.1f}s"
    with zipfile.ZipFile(target) as archive:
        names = archive.namelist()
        assert len(names) == EMPLOYEES
        assert archive.read(names[0]).startswith(b"%PDF-")
    db.expire_all()
    refreshed = db.get(PayrollExport, job.id)
    assert refreshed is not None
    assert refreshed.progress_done == EMPLOYEES


@pytest.mark.performance
def test_five_hundred_employee_merged_pdf_within_budget() -> None:
    views = [_view(index) for index in range(EMPLOYEES)]
    started = time.perf_counter()
    content, pages = payslip_service.render_merged_payslip_pdf(views)
    elapsed = time.perf_counter() - started

    assert content.startswith(b"%PDF-")
    assert pages == EMPLOYEES
    assert elapsed < MERGED_BUDGET_SECONDS, f"500-page merged PDF took {elapsed:.1f}s"
