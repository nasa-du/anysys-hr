"""Asynchronous batch export jobs and their download contract (spec 10.7–10.8).

Creation pins exactly one data source: the latest paid snapshot for an
``official`` job, or the current successful calculation run and its month status
for a ``preview`` job. Selection is the payroll-list filter (department
including descendants through frozen paths, position, keyword) or an explicit
employee subset. Zero matches and more than 1000 employees are rejected, and a
duplicate queued/running job for the same company + month + export type + mode
+ data source + filter hash returns the existing job.

Rendering happens in the worker. Downloads are only served for a succeeded job
whose artifact has not expired: not-ready and failed jobs are 409, an expired
or removed artifact is 410, and a missing job is 404. The audit row is the
single export record; batch downloads update its counter and last downloader
instead of appending rows, and amounts are never recorded.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, cast

from sqlalchemy import ColumnElement, func, or_
from sqlmodel import Session, col, select

from app.core.errors import DomainError
from app.enums import (
    PayrollExportStatus,
    PayrollExportType,
    PayrollMonthStatus,
)
from app.models import (
    Employee,
    PayrollCalcRun,
    PayrollExport,
    PayrollMonth,
    PayrollMonthSnapshot,
    PayrollResult,
    User,
    get_datetime_utc,
)
from app.schemas_payroll.exports import (
    ExportJobCreate,
    ExportJobPublic,
    ExportJobsPublic,
    ExportMode,
    ExportSourceKind,
    ExportSourcePublic,
)
from app.services.common import paginate
from app.services.companies import get_company_or_404
from app.services.payroll import month_state
from app.services.payroll import months as month_service
from app.services.payroll import snapshot as snapshot_service
from app.services.payroll.calc import context as calc_context
from app.services.payroll.common import user_display_name
from app.services.payroll.errors import PAYROLL_ERROR_MESSAGES, PayrollErrorCode
from app.services.payroll.export_render import content_disposition
from app.services.payroll.payslips import PAYSLIP_TEMPLATE_VERSION

MAX_BATCH_EMPLOYEES = 1000
EXPORT_TTL = timedelta(hours=24)
MIN_FREE_DISK_BYTES = 2 * 1024**3
MAX_ARTIFACT_BYTES = 200 * 1024**2
JOB_TIMEOUT = timedelta(minutes=10)
DEFAULT_EXPORTS_DIR = Path("/app/exports")
BATCH_EXPORT_TYPES = frozenset(
    {PayrollExportType.PAYSLIP_ZIP, PayrollExportType.PAYSLIP_MERGED}
)
PREVIEWABLE_STATUSES = frozenset(
    {PayrollMonthStatus.CALCULATED, PayrollMonthStatus.CONFIRMED}
)


@dataclass(frozen=True, slots=True)
class ExportCandidate:
    employee_id: uuid.UUID
    employee_no: str
    employee_name: str


@dataclass(frozen=True, slots=True)
class Selection:
    """A normalized batch selection, hashed for duplicate detection."""

    dept_id: uuid.UUID | None = None
    position_id: uuid.UUID | None = None
    keyword: str | None = None
    employee_ids: tuple[uuid.UUID, ...] | None = None

    def payload(self) -> dict[str, Any]:
        if self.employee_ids is not None:
            return {
                "employee_ids": sorted(str(employee_id) for employee_id in self.employee_ids)
            }
        data: dict[str, Any] = {}
        if self.dept_id is not None:
            data["dept_id"] = str(self.dept_id)
        if self.position_id is not None:
            data["position_id"] = str(self.position_id)
        if self.keyword is not None and self.keyword.strip():
            data["keyword"] = self.keyword.strip()
        return data

    def digest(self) -> str:
        raw = json.dumps(self.payload(), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(raw.encode("utf-8")).hexdigest()


@dataclass(frozen=True, slots=True)
class ExportDownload:
    path: Path
    filename: str
    ascii_filename: str
    media_type: str


@dataclass(frozen=True, slots=True)
class _Source:
    mode: ExportMode
    month_status: PayrollMonthStatus
    snapshot: PayrollMonthSnapshot | None
    calc_run: PayrollCalcRun | None


def exports_dir_from_env() -> Path:
    """Return the shared artifact directory; both backend and worker use it."""
    return Path(os.environ.get("PAYROLL_EXPORTS_DIR", str(DEFAULT_EXPORTS_DIR)))


def ensure_exports_dir(exports_dir: Path) -> None:
    """Create the shared export directory with owner-only permissions."""
    exports_dir.mkdir(parents=True, exist_ok=True)
    try:
        exports_dir.chmod(0o700)
    except OSError:
        # A mounted volume may not allow chmod; the mount owns the mode.
        pass


def free_disk_bytes(exports_dir: Path) -> int:
    """Free bytes on the filesystem that holds the export directory."""
    return shutil.disk_usage(exports_dir).free


def safe_artifact_path(
    exports_dir: Path, artifact_path: str | None
) -> Path | None:
    """Resolve a generated artifact name inside the export directory.

    Artifact names are generated job ids, never user input. A path with a
    directory component, an absolute path, or a result outside the export
    directory is rejected.
    """
    if artifact_path is None:
        return None
    relative = Path(artifact_path)
    if relative.name != artifact_path or relative.is_absolute():
        return None
    root = exports_dir.resolve()
    path = (root / relative).resolve()
    if root not in path.parents:
        return None
    return path


def _fail(code: PayrollErrorCode) -> DomainError:
    return DomainError(code, PAYROLL_ERROR_MESSAGES[code])


def _selection(payload: ExportJobCreate) -> Selection:
    if payload.employee_ids is not None:
        return Selection(employee_ids=tuple(dict.fromkeys(payload.employee_ids)))
    if payload.filter is None:
        return Selection()
    return Selection(
        dept_id=payload.filter.dept_id,
        position_id=payload.filter.position_id,
        keyword=payload.filter.keyword,
    )


def _resolve_source(
    session: Session,
    *,
    company_id: uuid.UUID,
    month: date,
    mode: ExportMode,
) -> tuple[_Source, PayrollMonth | None]:
    get_company_or_404(session, company_id)
    month_public = month_service.get_month(
        session, company_id=company_id, month=month
    )
    month_row = month_state.existing_month(session, company_id, month)
    snapshot = (
        snapshot_service.latest_snapshot(session, month_row.id)
        if month_row is not None
        else None
    )
    success_run = (
        calc_context.last_successful_run(session, month_row.id)
        if month_row is not None
        else None
    )
    if mode == "official":
        if snapshot is None:
            raise _fail(PayrollErrorCode.NO_PAID_SNAPSHOT)
        return (
            _Source(
                mode=mode,
                month_status=month_public.status,
                snapshot=snapshot,
                calc_run=None,
            ),
            month_row,
        )
    if success_run is None:
        raise _fail(PayrollErrorCode.NO_SUCCESSFUL_RUN)
    if month_public.status not in PREVIEWABLE_STATUSES:
        raise _fail(PayrollErrorCode.MONTH_NOT_PREVIEWABLE)
    return (
        _Source(
            mode=mode,
            month_status=month_public.status,
            snapshot=None,
            calc_run=success_run,
        ),
        month_row,
    )


def _keyword_matches(employee_no: str, employee_name: str, keyword: str) -> bool:
    needle = keyword.casefold()
    return (
        needle in employee_no.casefold() or needle in employee_name.casefold()
    )


def _snapshot_candidates(
    payload: Mapping[str, Any], selection: Selection
) -> list[ExportCandidate]:
    raw_results = payload.get("results")
    if not isinstance(raw_results, list):
        return []
    candidates: list[ExportCandidate] = []
    for raw in raw_results:
        if not isinstance(raw, Mapping):
            continue
        if selection.dept_id is not None:
            path = raw.get("dept_path")
            if not isinstance(path, list) or not any(
                isinstance(node, Mapping)
                and str(node.get("id")) == str(selection.dept_id)
                for node in path
            ):
                continue
        if selection.position_id is not None and str(
            raw.get("position_id")
        ) != str(selection.position_id):
            continue
        employee_no = str(raw.get("employee_no", ""))
        employee_name = str(raw.get("employee_name", ""))
        if selection.keyword and not _keyword_matches(
            employee_no, employee_name, selection.keyword
        ):
            continue
        candidates.append(
            ExportCandidate(
                employee_id=uuid.UUID(str(raw["employee_id"])),
                employee_no=employee_no,
                employee_name=employee_name,
            )
        )
    return candidates


def _current_candidates(
    session: Session,
    *,
    month_row: PayrollMonth,
    selection: Selection,
) -> list[ExportCandidate]:
    conditions: list[ColumnElement[bool]] = [
        col(PayrollResult.payroll_month_id) == month_row.id,
        col(PayrollResult.company_id) == month_row.company_id,
    ]
    if selection.dept_id is not None:
        conditions.append(
            col(PayrollResult.dept_path).contains([{"id": str(selection.dept_id)}])
        )
    if selection.position_id is not None:
        conditions.append(col(PayrollResult.position_id) == selection.position_id)
    if selection.keyword:
        pattern = f"%{selection.keyword}%"
        conditions.append(
            or_(
                col(Employee.employee_no).ilike(pattern),
                col(Employee.name).ilike(pattern),
            )
        )
    rows = session.exec(
        select(PayrollResult.employee_id, Employee.employee_no, Employee.name)
        .join(Employee, col(PayrollResult.employee_id) == col(Employee.id))
        .where(*conditions)
    ).all()
    return [
        ExportCandidate(
            employee_id=employee_id,
            employee_no=employee_no,
            employee_name=employee_name,
        )
        for employee_id, employee_no, employee_name in rows
    ]


def _source_candidates(
    session: Session,
    *,
    source: _Source,
    month_row: PayrollMonth | None,
    selection: Selection,
) -> list[ExportCandidate]:
    if source.snapshot is not None:
        payload = (
            source.snapshot.payload
            if isinstance(source.snapshot.payload, Mapping)
            else {}
        )
        return _snapshot_candidates(payload, selection)
    assert month_row is not None
    return _current_candidates(session, month_row=month_row, selection=selection)


def _select_candidates(
    session: Session,
    *,
    source: _Source,
    month_row: PayrollMonth | None,
    selection: Selection,
) -> list[ExportCandidate]:
    candidates = _source_candidates(
        session, source=source, month_row=month_row, selection=selection
    )
    if selection.employee_ids is not None:
        by_id = {candidate.employee_id: candidate for candidate in candidates}
        requested = selection.employee_ids
        missing = [employee_id for employee_id in requested if employee_id not in by_id]
        if missing:
            raise _fail(PayrollErrorCode.EMPLOYEE_NOT_IN_SCOPE)
        candidates = [by_id[employee_id] for employee_id in requested]
    # Batch order is employee-number ascending; ids break ties.
    candidates = sorted(
        {candidate.employee_id: candidate for candidate in candidates}.values(),
        key=lambda candidate: (candidate.employee_no, str(candidate.employee_id)),
    )
    if not candidates:
        raise _fail(PayrollErrorCode.NO_MATCHING_EMPLOYEES)
    if len(candidates) > MAX_BATCH_EMPLOYEES:
        raise _fail(PayrollErrorCode.BATCH_TOO_LARGE)
    return candidates


def _record_failed_creation(
    session: Session,
    *,
    payload: ExportJobCreate,
    actor: User,
    selection: Selection,
    snapshot: PayrollMonthSnapshot | None = None,
    calc_run: PayrollCalcRun | None = None,
    month_status: PayrollMonthStatus | None = None,
    code: PayrollErrorCode,
) -> None:
    now = get_datetime_utc()
    session.add(
        PayrollExport(
            company_id=payload.company_id,
            month=date.fromisoformat(f"{payload.month}-01"),
            export_type=PayrollExportType(payload.export_type),
            format="zip" if payload.export_type == "payslip_zip" else "pdf",
            mode=payload.mode,
            snapshot_id=snapshot.id if snapshot is not None else None,
            snapshot_version=snapshot.version if snapshot is not None else None,
            calc_run_id=calc_run.id if calc_run is not None else None,
            month_status_at_creation=(
                month_status.value if month_status is not None else None
            ),
            filter=selection.payload(),
            filter_hash=selection.digest(),
            employee_count=0,
            status=PayrollExportStatus.FAILED,
            progress_done=0,
            progress_total=0,
            error_code=code.value,
            error_message=PAYROLL_ERROR_MESSAGES[code],
            created_at=now,
            started_at=now,
            finished_at=now,
            operator_id=actor.id,
            operator_name=user_display_name(actor),
            template_version=PAYSLIP_TEMPLATE_VERSION,
        )
    )
    session.commit()


def _duplicate_job(
    session: Session,
    *,
    payload: ExportJobCreate,
    source: _Source,
    filter_hash: str,
) -> PayrollExport | None:
    statement = select(PayrollExport).where(
        col(PayrollExport.company_id) == payload.company_id,
        col(PayrollExport.month) == date.fromisoformat(f"{payload.month}-01"),
        col(PayrollExport.export_type) == payload.export_type,
        col(PayrollExport.mode) == payload.mode,
        col(PayrollExport.filter_hash) == filter_hash,
        col(PayrollExport.status).in_(
            [PayrollExportStatus.QUEUED, PayrollExportStatus.RUNNING]
        ),
    )
    if source.snapshot is not None:
        statement = statement.where(
            col(PayrollExport.snapshot_id) == source.snapshot.id
        )
    if source.calc_run is not None:
        statement = statement.where(
            col(PayrollExport.calc_run_id) == source.calc_run.id
        )
    return session.exec(
        statement.order_by(
            col(PayrollExport.created_at).asc(), col(PayrollExport.id).asc()
        )
    ).first()


def create_export_job(
    session: Session, *, payload: ExportJobCreate, actor: User
) -> tuple[ExportJobPublic, bool]:
    """Create a queued batch job, or return the identical existing job."""
    selection = _selection(payload)
    month_start = date.fromisoformat(f"{payload.month}-01")
    snapshot: PayrollMonthSnapshot | None = None
    calc_run: PayrollCalcRun | None = None
    month_status: PayrollMonthStatus | None = None
    try:
        source, month_row = _resolve_source(
            session,
            company_id=payload.company_id,
            month=month_start,
            mode=payload.mode,
        )
        snapshot = source.snapshot
        calc_run = source.calc_run
        month_status = source.month_status
        candidates = _select_candidates(
            session,
            source=source,
            month_row=month_row,
            selection=selection,
        )
        existing = _duplicate_job(
            session, payload=payload, source=source, filter_hash=selection.digest()
        )
        if existing is not None:
            return export_job_public(existing), False

        now = get_datetime_utc()
        job = PayrollExport(
            company_id=payload.company_id,
            month=month_start,
            export_type=PayrollExportType(payload.export_type),
            format="zip" if payload.export_type == "payslip_zip" else "pdf",
            mode=payload.mode,
            snapshot_id=snapshot.id if snapshot is not None else None,
            snapshot_version=snapshot.version if snapshot is not None else None,
            calc_run_id=calc_run.id if calc_run is not None else None,
            month_status_at_creation=month_status.value,
            filter=selection.payload(),
            filter_hash=selection.digest(),
            employee_count=len(candidates),
            status=PayrollExportStatus.QUEUED,
            progress_done=0,
            progress_total=len(candidates),
            created_at=now,
            operator_id=actor.id,
            operator_name=user_display_name(actor),
            template_version=PAYSLIP_TEMPLATE_VERSION,
        )
        session.add(job)
        session.commit()
        session.refresh(job)
        return export_job_public(job), True
    except DomainError as error:
        if error.code == PayrollErrorCode.NOT_FOUND.value:
            # A missing company has no valid FK target for an audit row.
            raise
        _record_failed_creation(
            session,
            payload=payload,
            actor=actor,
            selection=selection,
            snapshot=snapshot,
            calc_run=calc_run,
            month_status=month_status,
            code=PayrollErrorCode(error.code),
        )
        raise


def selection_from_job(job: PayrollExport) -> Selection:
    """Reconstruct the normalized selection stored on an export row."""
    stored = job.filter if isinstance(job.filter, Mapping) else {}
    raw_ids = stored.get("employee_ids")
    if isinstance(raw_ids, list):
        return Selection(
            employee_ids=tuple(uuid.UUID(str(employee_id)) for employee_id in raw_ids)
        )
    dept_id = stored.get("dept_id")
    position_id = stored.get("position_id")
    keyword = stored.get("keyword")
    return Selection(
        dept_id=uuid.UUID(str(dept_id)) if dept_id is not None else None,
        position_id=(
            uuid.UUID(str(position_id)) if position_id is not None else None
        ),
        keyword=str(keyword) if keyword is not None else None,
    )


def job_source(session: Session, job: PayrollExport) -> tuple[_Source, PayrollMonth]:
    """Re-verify the pinned source immediately before worker rendering."""
    month_row = month_state.existing_month(session, job.company_id, job.month)
    if month_row is None:
        # The month row is the anchor for both source kinds.
        raise _fail(PayrollErrorCode.SOURCE_CHANGED)
    if job.snapshot_id is not None:
        snapshot = session.get(PayrollMonthSnapshot, job.snapshot_id)
        if (
            snapshot is None
            or snapshot.payroll_month_id != month_row.id
        ):
            raise _fail(PayrollErrorCode.SOURCE_CHANGED)
        return (
            _Source(
                mode="official",
                month_status=month_row.status,
                snapshot=snapshot,
                calc_run=None,
            ),
            month_row,
        )
    if job.calc_run_id is not None:
        current = calc_context.last_successful_run(session, month_row.id)
        month_public = month_service.get_month(
            session, company_id=job.company_id, month=job.month
        )
        if (
            current is None
            or current.id != job.calc_run_id
            or month_public.status not in PREVIEWABLE_STATUSES
        ):
            raise _fail(PayrollErrorCode.SOURCE_CHANGED)
        return (
            _Source(
                mode="preview",
                month_status=month_public.status,
                snapshot=None,
                calc_run=current,
            ),
            month_row,
        )
    raise _fail(PayrollErrorCode.SOURCE_CHANGED)


def job_candidates(
    session: Session,
    job: PayrollExport,
    *,
    source: _Source,
    month_row: PayrollMonth,
) -> list[ExportCandidate]:
    """Re-select the pinned employees; a changed set fails the job."""
    candidates = _select_candidates(
        session,
        source=source,
        month_row=month_row,
        selection=selection_from_job(job),
    )
    if len(candidates) != job.employee_count:
        raise _fail(PayrollErrorCode.SOURCE_CHANGED)
    return candidates


def export_source(job: PayrollExport) -> ExportSourcePublic:
    kind: ExportSourceKind
    if job.snapshot_id is not None:
        kind = "snapshot"
    elif job.calc_run_id is not None:
        kind = "calc_run"
    else:
        kind = "none"
    return ExportSourcePublic(
        kind=kind,
        snapshot_id=job.snapshot_id,
        snapshot_version=job.snapshot_version,
        calc_run_id=job.calc_run_id,
        month_status_at_creation=(
            PayrollMonthStatus(job.month_status_at_creation)
            if job.month_status_at_creation is not None
            else None
        ),
    )


def export_job_public(
    job: PayrollExport, *, now: datetime | None = None
) -> ExportJobPublic:
    current = now or get_datetime_utc()
    artifact_available = (
        job.status is PayrollExportStatus.SUCCEEDED
        and job.artifact_path is not None
        and job.artifact_deleted_at is None
        and job.expires_at is not None
        and job.expires_at > current
    )
    return ExportJobPublic(
        id=job.id,
        company_id=job.company_id,
        month=job.month.strftime("%Y-%m"),
        export_type=job.export_type,
        format=job.format,
        mode=cast(ExportMode | None, job.mode),
        source=export_source(job),
        filter=job.filter,
        filter_hash=job.filter_hash,
        employee_count=job.employee_count,
        status=job.status,
        progress_done=job.progress_done,
        progress_total=job.progress_total,
        error_code=job.error_code,
        error_message=job.error_message,
        created_at=job.created_at,
        started_at=job.started_at,
        finished_at=job.finished_at,
        artifact_available=artifact_available,
        artifact_size=job.artifact_size,
        expires_at=job.expires_at,
        artifact_deleted_at=job.artifact_deleted_at,
        operator_id=job.operator_id,
        operator_name=job.operator_name,
        template_version=job.template_version,
        download_count=job.download_count,
        last_downloaded_by=job.last_downloaded_by,
        last_downloaded_by_name=job.last_downloaded_by_name,
        last_downloaded_at=job.last_downloaded_at,
    )


def list_export_jobs(
    session: Session,
    *,
    company_id: uuid.UUID,
    month: date | None,
    export_type: PayrollExportType | None,
    status: PayrollExportStatus | None,
    skip: int,
    limit: int,
) -> ExportJobsPublic:
    """Return the export audit list, newest first."""
    get_company_or_404(session, company_id)
    statement = select(PayrollExport).where(col(PayrollExport.company_id) == company_id)
    count_statement = (
        select(func.count())
        .select_from(PayrollExport)
        .where(col(PayrollExport.company_id) == company_id)
    )
    if month is not None:
        month_start = month.replace(day=1)
        statement = statement.where(col(PayrollExport.month) == month_start)
        count_statement = count_statement.where(
            col(PayrollExport.month) == month_start
        )
    if export_type is not None:
        statement = statement.where(col(PayrollExport.export_type) == export_type)
        count_statement = count_statement.where(
            col(PayrollExport.export_type) == export_type
        )
    if status is not None:
        statement = statement.where(col(PayrollExport.status) == status)
        count_statement = count_statement.where(col(PayrollExport.status) == status)
    statement = statement.order_by(
        col(PayrollExport.created_at).desc(), col(PayrollExport.id).desc()
    )
    rows, count = paginate(
        session, statement, count_statement, skip=skip, limit=limit
    )
    return ExportJobsPublic(
        data=[export_job_public(job) for job in rows], count=count
    )


def get_export_job(session: Session, job_id: uuid.UUID) -> PayrollExport:
    job = session.get(PayrollExport, job_id)
    if job is None:
        raise _fail(PayrollErrorCode.EXPORT_JOB_NOT_FOUND)
    return job


def _job_filenames(job: PayrollExport) -> tuple[str, str]:
    period = job.month.strftime("%Y-%m")
    if job.export_type is PayrollExportType.PAYSLIP_ZIP:
        return f"工资条-{period}.zip", f"payroll-slips-{period}.zip"
    return f"工资条-{period}.pdf", f"payroll-slips-{period}.pdf"


def download_export(
    session: Session,
    *,
    job_id: uuid.UUID,
    actor: User,
    exports_dir: Path,
) -> ExportDownload:
    """Validate a job artifact, count the download, and return its path."""
    job = get_export_job(session, job_id)
    now = get_datetime_utc()
    if job.status is PayrollExportStatus.EXPIRED or (
        job.expires_at is not None and job.expires_at <= now
    ) or job.artifact_deleted_at is not None:
        raise _fail(PayrollErrorCode.EXPORT_EXPIRED)
    if job.status is PayrollExportStatus.FAILED:
        raise _fail(PayrollErrorCode.EXPORT_FAILED)
    if job.status is not PayrollExportStatus.SUCCEEDED:
        raise _fail(PayrollErrorCode.EXPORT_NOT_READY)
    if job.artifact_path is None:
        raise _fail(PayrollErrorCode.EXPORT_EXPIRED)
    path = safe_artifact_path(exports_dir, job.artifact_path)
    if path is None or not path.is_file():
        raise _fail(PayrollErrorCode.EXPORT_EXPIRED)

    filename, ascii_filename = _job_filenames(job)
    job.download_count += 1
    job.last_downloaded_by = actor.id
    job.last_downloaded_by_name = user_display_name(actor)
    job.last_downloaded_at = now
    session.add(job)
    session.commit()
    return ExportDownload(
        path=path,
        filename=filename,
        ascii_filename=ascii_filename,
        media_type=(
            "application/zip"
            if job.export_type is PayrollExportType.PAYSLIP_ZIP
            else "application/pdf"
        ),
    )


def download_headers(download: ExportDownload) -> dict[str, str]:
    return {
        "Content-Disposition": content_disposition(
            download.filename, download.ascii_filename
        ),
        "Cache-Control": "no-store",
    }


__all__ = [
    "BATCH_EXPORT_TYPES",
    "EXPORT_TTL",
    "ExportCandidate",
    "ExportDownload",
    "JOB_TIMEOUT",
    "MAX_ARTIFACT_BYTES",
    "MAX_BATCH_EMPLOYEES",
    "MIN_FREE_DISK_BYTES",
    "Selection",
    "create_export_job",
    "download_export",
    "download_headers",
    "ensure_exports_dir",
    "export_job_public",
    "exports_dir_from_env",
    "free_disk_bytes",
    "get_export_job",
    "job_candidates",
    "job_source",
    "list_export_jobs",
    "safe_artifact_path",
    "selection_from_job",
]
