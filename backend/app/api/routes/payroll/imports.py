"""Payroll monthly import endpoints (spec 12.3.8).

Eight routes: preview, template download, mapping template, batch history,
batch detail, batch rows, commit, and discard. Commit never calculates; it only
marks the month as needing recalculation.
"""

import uuid
from datetime import date
from typing import Annotated, Any

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile
from fastapi.responses import Response

from app.api.deps import CurrentUser, SessionDep, payroll_access
from app.core.downloads import XLSX_MEDIA_TYPE, xlsx_response
from app.core.errors import ErrorResponse
from app.enums import (
    ImportSeverity,
    ImportTemplateVariant,
    PayrollImportBatchStatus,
    PayrollImportRowStatus,
)
from app.schemas_attendance.common import MonthString
from app.schemas_payroll.imports import (
    ImportBatchRowsPublic,
    PayrollImportBatchesPublic,
    PayrollImportBatchPublic,
    PayrollImportCommitPublic,
    PayrollImportMappingTemplatePublic,
    PayrollImportPreviewPublic,
)
from app.services.importing import parsing as import_parsing
from app.services.importing.header import decode_column_mapping
from app.services.payroll import import_template as template_service
from app.services.payroll import imports as import_service

router = APIRouter(
    prefix="/payroll/imports",
    tags=["payroll-imports"],
    dependencies=[Depends(payroll_access)],
)

ERROR_RESPONSES: dict[int | str, dict[str, Any]] = {
    404: {"model": ErrorResponse},
    409: {"model": ErrorResponse},
    413: {"model": ErrorResponse},
    415: {"model": ErrorResponse},
    422: {"model": ErrorResponse},
}

TEMPLATE_RESPONSES: dict[int | str, dict[str, Any]] = {
    200: {
        "content": {
            XLSX_MEDIA_TYPE: {"schema": {"type": "string", "format": "binary"}}
        },
        "description": "Single-sheet Excel import template",
    },
    404: {"model": ErrorResponse},
    422: {"model": ErrorResponse},
}

Skip = Annotated[int, Query(ge=0)]
Limit = Annotated[int, Query(ge=1, le=500)]
OptionalMonth = Annotated[MonthString | None, Query()]


@router.post(
    "/preview",
    response_model=PayrollImportPreviewPublic,
    responses=ERROR_RESPONSES,
)
def preview_imports(
    session: SessionDep,
    current_user: CurrentUser,
    company_id: Annotated[uuid.UUID, Form()],
    month: Annotated[MonthString, Form()],
    file: Annotated[UploadFile | None, File()] = None,
    text: Annotated[str | None, Form()] = None,
    sheet_name: Annotated[str | None, Form()] = None,
    column_mapping: Annotated[str | None, Form()] = None,
) -> Any:
    """Parse an uploaded or pasted file and return a persistent preview batch."""
    content: bytes | None = None
    file_name: str | None = None
    if file is not None:
        content = file.file.read(import_parsing.MAX_FILE_BYTES + 1)
        file_name = file.filename

    return import_service.preview_import(
        session,
        company_id=company_id,
        month=date.fromisoformat(f"{month}-01"),
        operator=current_user,
        content=content,
        text=text,
        file_name=file_name,
        sheet_name=sheet_name,
        column_mapping=decode_column_mapping(column_mapping),
    )


@router.get(
    "/mapping-template",
    response_model=PayrollImportMappingTemplatePublic,
    responses=ERROR_RESPONSES,
)
def read_mapping_template(session: SessionDep, company_id: uuid.UUID) -> Any:
    """Return the mapping saved by the last successful commit; 404 when absent."""
    return import_service.read_mapping_template(session, company_id=company_id)


@router.get(
    "/template",
    response_class=Response,
    responses=TEMPLATE_RESPONSES,
)
def read_import_template(
    session: SessionDep,
    company_id: uuid.UUID,
    variant: ImportTemplateVariant,
) -> Response:
    """Download the header-only or three-row sample payroll workbook.

    The company is validated first because every payroll import endpoint is
    company-scoped; the columns themselves come from the system-wide field
    definitions shared with the import parser.
    """
    template = template_service.build_payroll_template(
        session, company_id=company_id, variant=variant
    )
    return xlsx_response(
        content=template.content,
        filename=template.filename,
        ascii_filename=template.ascii_filename,
    )


@router.get("/", response_model=PayrollImportBatchesPublic, responses=ERROR_RESPONSES)
def read_import_batches(
    session: SessionDep,
    company_id: uuid.UUID,
    month: OptionalMonth = None,
    status: PayrollImportBatchStatus | None = None,
    skip: Skip = 0,
    limit: Limit = 100,
) -> Any:
    """List batch history for one company, newest first, with month context."""
    return import_service.list_batches(
        session,
        company_id=company_id,
        month=date.fromisoformat(f"{month}-01") if month else None,
        status=status,
        skip=skip,
        limit=limit,
    )


@router.get(
    "/{batch_id}",
    response_model=PayrollImportBatchPublic,
    responses=ERROR_RESPONSES,
)
def read_import_batch(session: SessionDep, batch_id: uuid.UUID) -> Any:
    """Return one batch with counts, mapping, samples, and preview impact."""
    return import_service.get_batch(session, batch_id)


@router.get(
    "/{batch_id}/rows",
    response_model=ImportBatchRowsPublic,
    responses=ERROR_RESPONSES,
)
def read_import_batch_rows(
    session: SessionDep,
    batch_id: uuid.UUID,
    status: PayrollImportRowStatus | None = None,
    severity: ImportSeverity | None = None,
    skip: Skip = 0,
    limit: Limit = 100,
) -> Any:
    """Page the batch's normalized rows and their errors or warnings."""
    return import_service.list_batch_rows(
        session,
        batch_id,
        status=status,
        severity=severity,
        skip=skip,
        limit=limit,
    )


@router.post(
    "/{batch_id}/commit",
    response_model=PayrollImportCommitPublic,
    responses=ERROR_RESPONSES,
)
def commit_import(
    session: SessionDep,
    current_user: CurrentUser,
    batch_id: uuid.UUID,
) -> Any:
    """Commit a preview, superseding the scope's previous batch."""
    return import_service.commit_batch(session, batch_id, operator=current_user)


@router.post(
    "/{batch_id}/discard",
    response_model=PayrollImportBatchPublic,
    responses=ERROR_RESPONSES,
)
def discard_import(session: SessionDep, batch_id: uuid.UUID) -> Any:
    """Discard a preview and delete its staged rows."""
    return import_service.discard_batch(session, batch_id)
