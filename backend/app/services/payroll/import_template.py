"""Payroll monthly-input template workbooks (help module H3).

Headers come from the same column registry the payroll import parser uses:
工号, 姓名, and every enabled importable salary field in display order,
including custom import fields. Salary field definitions are system-wide, so
the workbook columns are the same for every company; the company is validated
because the download endpoint is company-scoped. A downloaded workbook maps in
the import wizard without overrides. The sample variant adds three placeholder
rows with simple amounts; payroll templates have no date columns.
"""

import uuid

from sqlmodel import Session

from app.enums import ImportTemplateVariant
from app.services.companies import get_company_or_404
from app.services.importing.template import (
    PLACEHOLDER_EMPLOYEES,
    SAMPLE_COMMENT,
    VARIANT_LABELS,
    ImportTemplateFile,
    render_import_template,
)
from app.services.payroll import import_columns

SHEET_TITLE = "薪资月度输入"
FILE_STEM = "薪资月度输入模板"
EMPLOYEE_NO_LABEL = "工号"
EMPLOYEE_NAME_LABEL = "姓名"
IDENTIFIER_HEADERS = (EMPLOYEE_NO_LABEL, EMPLOYEE_NAME_LABEL)
SAMPLE_AMOUNTS = ("100.00", "200.00", "300.00")


def template_headers(session: Session) -> list[str]:
    """The template header row: identifiers plus enabled importable fields."""
    registry = import_columns.build_registry(session)
    return [
        *IDENTIFIER_HEADERS,
        *(spec.label for spec in registry.importable),
    ]


def _sample_rows(headers: list[str]) -> list[list[str]]:
    amount_count = len(headers) - len(IDENTIFIER_HEADERS)
    return [
        [employee_no, name, *([SAMPLE_AMOUNTS[index]] * amount_count)]
        for index, (employee_no, name) in enumerate(PLACEHOLDER_EMPLOYEES)
    ]


def build_payroll_template(
    session: Session,
    *,
    company_id: uuid.UUID,
    variant: ImportTemplateVariant,
) -> ImportTemplateFile:
    """Validate the company, then build the requested payroll workbook variant."""
    get_company_or_404(session, company_id)
    headers = template_headers(session)
    variant_label = VARIANT_LABELS[variant]
    is_sample = variant is ImportTemplateVariant.SAMPLE
    content = render_import_template(
        sheet_title=SHEET_TITLE,
        headers=headers,
        rows=_sample_rows(headers) if is_sample else [],
        header_comment=SAMPLE_COMMENT if is_sample else None,
    )
    return ImportTemplateFile(
        content=content,
        filename=f"{FILE_STEM}-{variant_label}.xlsx",
        ascii_filename=f"payroll-import-template-{variant.value}.xlsx",
    )
