"""Asynchronous batch export endpoints (spec 12.3.15).

Four routes: create a ZIP or merged-PDF payslip job (202 for a new job, 200
for an identical queued/running one), list the export audit, read one job, and
download its artifact. Downloads use authenticated file responses only; the
shared export directory is never exposed statically.
"""

import uuid
from datetime import date
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Query, Response
from fastapi.responses import FileResponse

from app.api.deps import CurrentUser, SessionDep, payroll_access
from app.core.errors import ErrorResponse
from app.enums import PayrollExportStatus, PayrollExportType
from app.schemas_payroll.common import MONTH_PATTERN
from app.schemas_payroll.exports import (
    ExportJobCreate,
    ExportJobPublic,
    ExportJobsPublic,
)
from app.services.payroll import exports as export_service

router = APIRouter(
    prefix="/payroll",
    tags=["payroll-exports"],
    dependencies=[Depends(payroll_access)],
)

ERROR_RESPONSES: dict[int | str, dict[str, Any]] = {
    404: {"model": ErrorResponse},
    409: {"model": ErrorResponse},
    410: {"model": ErrorResponse},
    422: {"model": ErrorResponse},
}

DOWNLOAD_RESPONSES: dict[int | str, dict[str, Any]] = {
    **ERROR_RESPONSES,
    200: {
        "content": {
            "application/octet-stream": {
                "schema": {"type": "string", "format": "binary"}
            }
        },
        "description": "Export artifact (ZIP or PDF)",
    },
}

Skip = Annotated[int, Query(ge=0)]
Limit = Annotated[int, Query(ge=1, le=500)]
PayrollMonthQuery = Annotated[str, Query(pattern=MONTH_PATTERN)]


def _month_start(value: str) -> date:
    return date.fromisoformat(f"{value}-01")


@router.post(
    "/exports/",
    response_model=ExportJobPublic,
    status_code=202,
    responses=ERROR_RESPONSES,
)
def create_payroll_export(
    response: Response,
    session: SessionDep,
    current_user: CurrentUser,
    payload: ExportJobCreate,
) -> Any:
    """Create a batch job, or return the identical existing job with 200."""
    response.headers["Cache-Control"] = "no-store"
    job, created = export_service.create_export_job(
        session, payload=payload, actor=current_user
    )
    if not created:
        response.status_code = 200
    return job


@router.get(
    "/exports/",
    response_model=ExportJobsPublic,
    responses=ERROR_RESPONSES,
)
def read_payroll_exports(
    response: Response,
    session: SessionDep,
    company_id: uuid.UUID,
    month: PayrollMonthQuery | None = None,
    export_type: PayrollExportType | None = None,
    status: PayrollExportStatus | None = None,
    skip: Skip = 0,
    limit: Limit = 100,
) -> Any:
    """List export records, newest first; this is the export audit list."""
    response.headers["Cache-Control"] = "no-store"
    return export_service.list_export_jobs(
        session,
        company_id=company_id,
        month=_month_start(month) if month is not None else None,
        export_type=export_type,
        status=status,
        skip=skip,
        limit=limit,
    )


@router.get(
    "/exports/{job_id}",
    response_model=ExportJobPublic,
    responses=ERROR_RESPONSES,
)
def read_payroll_export(
    response: Response, session: SessionDep, job_id: uuid.UUID
) -> Any:
    """Poll one export job's status, progress, and artifact expiry."""
    response.headers["Cache-Control"] = "no-store"
    job = export_service.get_export_job(session, job_id)
    return export_service.export_job_public(job)


@router.get(
    "/exports/{job_id}/download",
    response_class=Response,
    responses=DOWNLOAD_RESPONSES,
)
def download_payroll_export(
    session: SessionDep,
    current_user: CurrentUser,
    job_id: uuid.UUID,
) -> Response:
    """Stream a finished artifact and count the download on the audit row."""
    download = export_service.download_export(
        session,
        job_id=job_id,
        actor=current_user,
        exports_dir=export_service.exports_dir_from_env(),
    )
    return FileResponse(
        path=download.path,
        media_type=download.media_type,
        headers=export_service.download_headers(download),
    )
