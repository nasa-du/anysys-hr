"""Factories for payroll test data.

Factories only build database state; business rules are exercised through the
service/API layer instead.
"""

import uuid
from datetime import date
from decimal import Decimal
from typing import Any

from sqlmodel import Session, SQLModel

from app.enums import (
    PayrollExportStatus,
    PayrollExportType,
    PayrollMonthStatus,
)
from app.models import (
    CalcScheme,
    Company,
    CompensationComposition,
    PayrollExport,
    PayrollMonth,
    Position,
    PositionPayrollConfig,
    WorkdayParam,
)
from tests.utils.factories import create_company
from tests.utils.utils import random_upper_code

DEFAULT_EXPORT_MONTH = date(2026, 9, 1)


def _persist[ModelT: SQLModel](db: Session, entity: ModelT) -> ModelT:
    db.add(entity)
    db.commit()
    db.refresh(entity)
    return entity


def build_payroll_export(
    *,
    company_id: uuid.UUID,
    status: PayrollExportStatus = PayrollExportStatus.QUEUED,
    month: date = DEFAULT_EXPORT_MONTH,
    export_type: PayrollExportType = PayrollExportType.PAYSLIP_ZIP,
    format: str = "zip",
    **overrides: Any,
) -> PayrollExport:
    """Build an unsaved export row; batch tests add many of these at once."""
    return PayrollExport(
        company_id=company_id,
        month=month,
        export_type=export_type,
        format=format,
        status=status,
        **overrides,
    )


def create_payroll_export(
    db: Session,
    *,
    company: Company | None = None,
    status: PayrollExportStatus = PayrollExportStatus.QUEUED,
    **overrides: Any,
) -> PayrollExport:
    company_id = overrides.pop("company_id", None)
    if company is None and company_id is not None:
        company = db.get(Company, company_id)
    company = company or create_company(db)
    job = build_payroll_export(
        company_id=company.id,
        status=status,
        **overrides,
    )
    return _persist(db, job)


def create_composition_identity(
    db: Session,
    *,
    company: Company,
    comp_code: str | None = None,
    comp_name: str = "标准薪资构成",
    is_active: bool = True,
) -> CompensationComposition:
    """Create a composition identity; amount versions are not needed here."""
    composition = CompensationComposition(
        company_id=company.id,
        comp_code=comp_code or random_upper_code("COMP"),
        comp_name=comp_name,
        is_active=is_active,
    )
    return _persist(db, composition)


def create_calc_scheme(
    db: Session,
    *,
    company: Company,
    calc_code: str | None = None,
    calc_name: str = "标准计算方案",
    is_active: bool = True,
) -> CalcScheme:
    """Create a minimal company-scoped calculation scheme."""
    scheme = CalcScheme(
        company_id=company.id,
        calc_code=calc_code or random_upper_code("S"),
        calc_name=calc_name,
        is_active=is_active,
    )
    return _persist(db, scheme)


def create_workday_param(
    db: Session,
    *,
    company: Company,
    workday_code: str | None = None,
    workday_name: str = "标准工作日参数",
    is_active: bool = True,
) -> WorkdayParam:
    """Create a minimal company-scoped workday parameter set."""
    workday = WorkdayParam(
        company_id=company.id,
        workday_code=workday_code or random_upper_code("W"),
        workday_name=workday_name,
        work_hours=Decimal("8.00"),
        min_wage=Decimal("2000.00"),
        is_active=is_active,
    )
    return _persist(db, workday)


def create_position_assembly(
    db: Session,
    *,
    position: Position,
    comp_id: uuid.UUID,
    calc_scheme_id: uuid.UUID,
    workday_param_id: uuid.UUID,
) -> PositionPayrollConfig:
    """Assemble a position with the three payroll references."""
    assembly = PositionPayrollConfig(
        position_id=position.id,
        comp_id=comp_id,
        calc_scheme_id=calc_scheme_id,
        workday_param_id=workday_param_id,
    )
    return _persist(db, assembly)


def create_payroll_month(
    db: Session,
    *,
    company: Company,
    month: date | None = None,
    status: PayrollMonthStatus = PayrollMonthStatus.DRAFT,
    config_stale: bool = False,
    config_stale_detail: dict[str, Any] | None = None,
) -> PayrollMonth:
    """Create one company payroll month in the requested state."""
    row = PayrollMonth(
        company_id=company.id,
        month=(month or DEFAULT_EXPORT_MONTH).replace(day=1),
        status=status,
        config_stale=config_stale,
        config_stale_detail=config_stale_detail,
    )
    return _persist(db, row)
