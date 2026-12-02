import uuid
from datetime import date
from typing import Annotated, Any

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile
from fastapi.responses import Response

from app.api.deps import CurrentUser, SessionDep, attendance_access
from app.core.downloads import XLSX_MEDIA_TYPE, content_disposition
from app.core.errors import ErrorResponse
from app.enums import (
    ImportBatchStatus,
    ImportDataType,
    ImportSeverity,
    ImportTemplateVariant,
)
from app.schemas_attendance.common import MonthString
from app.schemas_attendance.imports import (
    ImportBatchErrorsPublic,
    ImportBatchesPublic,
    ImportBatchPublic,
    ImportBatchRecordsPublic,
    ImportCommitPublic,
    ImportMappingTemplatePublic,
    ImportPreviewPublic,
)
from app.services.attendance import import_template as template_service
from app.services.attendance import imports as import_service
from app.services.importing import parsing as import_parsing
from app.services.importing.header import decode_column_mapping

router = APIRouter(
    prefix="/attendance/imports",
    tags=["attendance-imports"],
    dependencies=[Depends(attendance_access)],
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
    422: {"model": ErrorResponse},
}

Skip = Annotated[int, Query(ge=0)]
Limit = Annotated[int, Query(ge=1, le=500)]
OptionalMonth = Annotated[MonthString | None, Query()]


@router.post(
    "/preview",
    response_model=ImportPreviewPublic,
    responses=ERROR_RESPONSES,
)
def preview_imports(
    session: SessionDep,
    current_user: CurrentUser,
    company_id: Annotated[uuid.UUID, Form()],
    data_type: Annotated[ImportDataType, Form()],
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

    overrides = decode_column_mapping(column_mapping)
    return import_service.preview_import(
        session,
        company_id=company_id,
        data_type=data_type,
        month=date.fromisoformat(f"{month}-01"),
        operator=current_user,
        content=content,
        text=text,
        file_name=file_name,
        sheet_name=sheet_name,
        column_mapping=overrides,
    )


@router.get("/", response_model=ImportBatchesPublic, responses=ERROR_RESPONSES)
def read_import_batches(
    session: SessionDep,
    company_id: uuid.UUID,
    data_type: ImportDataType | None = None,
    month: OptionalMonth = None,
    status: ImportBatchStatus | None = None,
    skip: Skip = 0,
    limit: Limit = 100,
) -> Any:
    """List batch history for one company, newest first."""
    return import_service.list_batches(
        session,
        company_id=company_id,
        data_type=data_type,
        month=date.fromisoformat(f"{month}-01") if month else None,
        status=status,
        skip=skip,
        limit=limit,
    )


@router.get(
    "/mapping-template",
    response_model=ImportMappingTemplatePublic,
    responses=ERROR_RESPONSES,
)
def read_mapping_template(
    session: SessionDep,
    company_id: uuid.UUID,
    data_type: ImportDataType,
) -> Any:
    """Return the saved mapping for one company and data type; 404 when absent."""
    return import_service.read_mapping_template(
        session, company_id=company_id, data_type=data_type
    )


@router.get(
    "/template",
    response_class=Response,
    responses=TEMPLATE_RESPONSES,
)
def read_import_template(
    data_type: ImportDataType,
    variant: ImportTemplateVariant,
) -> Response:
    """Download a header-only or three-row sample workbook for one data type."""
    template = template_service.build_attendance_template(
        data_type=data_type, variant=variant
    )
    return Response(
        content=template.content,
        media_type=XLSX_MEDIA_TYPE,
        headers={
            "Content-Disposition": content_disposition(
                template.filename, template.ascii_filename
            ),
            "Cache-Control": "no-store",
        },
    )


@router.get(
    "/{batch_id}",
    response_model=ImportBatchPublic,
    responses=ERROR_RESPONSES,
)
def read_import_batch(session: SessionDep, batch_id: uuid.UUID) -> Any:
    """Return one batch with counts, mapping, and the first 20 samples."""
    return import_service.get_batch(session, batch_id)


@router.get(
    "/{batch_id}/errors",
    response_model=ImportBatchErrorsPublic,
    responses=ERROR_RESPONSES,
)
def read_import_batch_errors(
    session: SessionDep,
    batch_id: uuid.UUID,
    severity: ImportSeverity | None = None,
    skip: Skip = 0,
    limit: Limit = 100,
) -> Any:
    """Page the batch's row-level errors and warnings."""
    return import_service.list_batch_errors(
        session,
        batch_id,
        severity=severity,
        skip=skip,
        limit=limit,
    )


@router.get(
    "/{batch_id}/records",
    response_model=ImportBatchRecordsPublic,
    responses=ERROR_RESPONSES,
)
def read_import_batch_records(
    session: SessionDep,
    batch_id: uuid.UUID,
    skip: Skip = 0,
    limit: Limit = 100,
) -> Any:
    """Page the batch's normalized records with the data-type union."""
    return import_service.list_batch_records(session, batch_id, skip=skip, limit=limit)


@router.post(
    "/{batch_id}/commit",
    response_model=ImportCommitPublic,
    responses=ERROR_RESPONSES,
)
def commit_import(
    session: SessionDep,
    current_user: CurrentUser,
    batch_id: uuid.UUID,
) -> Any:
    """Commit a preview, superseding the previous batch for the same scope."""
    return import_service.commit_batch(session, batch_id, operator=current_user)


@router.post(
    "/{batch_id}/discard",
    response_model=ImportBatchPublic,
    responses=ERROR_RESPONSES,
)
def discard_import(session: SessionDep, batch_id: uuid.UUID) -> Any:
    """Discard a preview batch and delete its staged rows."""
    return import_service.discard_batch(session, batch_id)


@router.post(
    "/{batch_id}/revoke",
    response_model=ImportBatchPublic,
    responses=ERROR_RESPONSES,
)
def revoke_import(session: SessionDep, batch_id: uuid.UUID) -> Any:
    """Revoke the active committed batch in an editable month."""
    return import_service.revoke_batch(session, batch_id)
