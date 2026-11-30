"""Payroll export worker (spec 10.7).

One worker process, one job at a time, four internal render processes. Jobs are
claimed from ``payroll_export`` with ``FOR UPDATE SKIP LOCKED``, the pinned data
source is re-verified immediately before rendering, and artifacts are written
to the shared volume as ``.{job_id}.tmp`` then ``os.replace``d into place with
owner-only permissions. A failed job is never retried: the user creates a new
job.

``expires_at`` is 24 hours after render completion. Housekeeping removes
expired artifacts (marking ``expired`` and ``artifact_deleted_at``), fails
timed-out running jobs with ``worker_lost``, and removes orphan files.
Restarting the worker marks every leftover ``running`` job ``worker_lost``.
"""

from __future__ import annotations

import logging
import os
import signal
import threading
import time
import zipfile
from collections import deque
from collections.abc import Callable, Iterator
from concurrent.futures import Future, ProcessPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeoutError
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlmodel import Session, col, select

from app.core.db import engine
from app.core.errors import DomainError
from app.enums import PayrollExportStatus, PayrollExportType
from app.models import (
    Company,
    Employee,
    PayrollExport,
    PayrollMonth,
    PayrollResult,
    get_datetime_utc,
)
from app.services.payroll import exports as export_service
from app.services.payroll import months as month_service
from app.services.payroll import payslips as payslip_service
from app.services.payroll.errors import PAYROLL_ERROR_MESSAGES, PayrollErrorCode
from app.services.payroll.payslips import PayslipView

logger = logging.getLogger("app.worker")

DEFAULT_POLL_SECONDS = 5.0
HOUSEKEEPING_SECONDS = 5 * 60
TMP_MAX_AGE = timedelta(hours=1)
RENDER_PROCESSES = 4


def exports_dir_from_env() -> Path:
    """Return the configured export directory, defaulting to the volume path."""
    return export_service.exports_dir_from_env()


def ensure_exports_dir(exports_dir: Path) -> None:
    """Create the shared export directory if the volume is not present yet."""
    export_service.ensure_exports_dir(exports_dir)


def free_disk_bytes(exports_dir: Path) -> int:
    """Free bytes on the filesystem that holds the export directory."""
    return export_service.free_disk_bytes(exports_dir)


class JobFailure(Exception):
    """A job failed with a stable payroll error code; never retried."""

    def __init__(self, code: PayrollErrorCode) -> None:
        super().__init__(PAYROLL_ERROR_MESSAGES[code])
        self.code = code


class _JobTimeout(JobFailure):
    def __init__(self) -> None:
        super().__init__(PayrollErrorCode.WORKER_LOST)


def _fail_row(job: PayrollExport, code: PayrollErrorCode, now: datetime) -> None:
    job.status = PayrollExportStatus.FAILED
    job.error_code = code.value
    job.error_message = PAYROLL_ERROR_MESSAGES[code]
    job.finished_at = now
    if job.started_at is None:
        job.started_at = now


def recover_running_jobs(
    session: Session, *, now: datetime | None = None
) -> int:
    """Fail every leftover ``running`` job at worker startup (``worker_lost``).

    The worker is a single instance; any running row when it starts belongs to
    a previous process that died and can never finish.
    """
    current = now or get_datetime_utc()
    rows = list(
        session.exec(
            select(PayrollExport).where(
                col(PayrollExport.status) == PayrollExportStatus.RUNNING
            )
        ).all()
    )
    for job in rows:
        _fail_row(job, PayrollErrorCode.WORKER_LOST, current)
        session.add(job)
    session.commit()
    return len(rows)


def fail_timed_out_jobs(
    session: Session,
    *,
    now: datetime | None = None,
    timeout: timedelta = export_service.JOB_TIMEOUT,
) -> int:
    """Fail running jobs older than the hard timeout with ``worker_lost``."""
    current = now or get_datetime_utc()
    cutoff = current - timeout
    rows = list(
        session.exec(
            select(PayrollExport).where(
                col(PayrollExport.status) == PayrollExportStatus.RUNNING,
                col(PayrollExport.started_at) < cutoff,
            )
        ).all()
    )
    for job in rows:
        _fail_row(job, PayrollErrorCode.WORKER_LOST, current)
        session.add(job)
    session.commit()
    return len(rows)


def claim_next_job(session: Session) -> PayrollExport | None:
    """Claim the oldest queued job with ``FOR UPDATE SKIP LOCKED``."""
    statement = (
        select(PayrollExport)
        .where(col(PayrollExport.status) == PayrollExportStatus.QUEUED)
        .order_by(
            col(PayrollExport.created_at).asc(), col(PayrollExport.id).asc()
        )
        .with_for_update(skip_locked=True)
    )
    job = session.exec(statement).first()
    if job is None:
        return None
    now = get_datetime_utc()
    job.status = PayrollExportStatus.RUNNING
    job.started_at = now
    job.progress_done = 0
    job.progress_total = job.employee_count
    session.add(job)
    session.commit()
    session.refresh(job)
    return job


def _deadline(job: PayrollExport) -> datetime:
    started = job.started_at or get_datetime_utc()
    return started + export_service.JOB_TIMEOUT


def _remaining(deadline: datetime) -> float:
    remaining = (deadline - get_datetime_utc()).total_seconds()
    if remaining <= 0:
        raise _JobTimeout()
    return remaining


def _build_views(
    session: Session,
    *,
    job: PayrollExport,
    source: export_service._Source,
    month_row: PayrollMonth,
    candidates: list[export_service.ExportCandidate],
) -> list[tuple[export_service.ExportCandidate, PayslipView]]:
    company = session.get(Company, job.company_id)
    company_name = company.company_name if company is not None else ""
    month_label = job.month.strftime("%Y-%m")
    if source.snapshot is not None:
        payload = (
            source.snapshot.payload
            if isinstance(source.snapshot.payload, dict)
            else {}
        )
        views: list[tuple[export_service.ExportCandidate, PayslipView]] = []
        for candidate in candidates:
            entry = payslip_service.snapshot_entry(
                payload, employee_id=candidate.employee_id
            )
            if entry is None:
                raise JobFailure(PayrollErrorCode.EMPLOYEE_NOT_IN_SCOPE)
            views.append(
                (
                    candidate,
                    payslip_service.official_view(
                        company_name=company_name,
                        month_label=month_label,
                        entry=entry,
                        snapshot=source.snapshot,
                    ),
                )
            )
        return views

    month_public = month_service.get_month(
        session, company_id=job.company_id, month=job.month
    )
    employee_ids = [candidate.employee_id for candidate in candidates]
    result_rows = list(
        session.exec(
            select(PayrollResult).where(
                col(PayrollResult.payroll_month_id) == month_row.id,
                col(PayrollResult.employee_id).in_(employee_ids),
            )
        ).all()
    )
    results = {result.employee_id: result for result in result_rows}
    employees = {
        employee.id: employee
        for employee in session.exec(
            select(Employee).where(col(Employee.id).in_(employee_ids))
        ).all()
    }
    ordered_results: list[PayrollResult] = []
    for candidate in candidates:
        result = results.get(candidate.employee_id)
        if result is None or candidate.employee_id not in employees:
            raise JobFailure(PayrollErrorCode.EMPLOYEE_NOT_IN_SCOPE)
        ordered_results.append(result)
    batch_views = payslip_service.build_preview_views(
        session,
        company_name=company_name,
        month_label=month_label,
        results=ordered_results,
        employees=employees,
        month_public=month_public,
    )
    return list(zip(candidates, batch_views, strict=True))


def _render_zip(
    views: list[tuple[export_service.ExportCandidate, PayslipView]],
    *,
    job: PayrollExport,
    tmp_path: Path,
    session: Session,
    deadline: datetime,
    render_pdf: Callable[[str], tuple[bytes, int]] | None = None,
) -> None:
    """Render one PDF per employee in four processes and write a ZIP."""
    renderer = render_pdf or payslip_service.render_payslip_pdf
    prepared: Iterator[tuple[str, str]] = (
        (
            payslip_service.payslip_filename(
                job.month,
                employee_no=candidate.employee_no,
                employee_name=candidate.employee_name,
            )[0],
            payslip_service.render_payslip_html(view),
        )
        for candidate, view in views
    )
    executor = ProcessPoolExecutor(max_workers=RENDER_PROCESSES)
    pending: deque[tuple[str, Future[tuple[bytes, int]]]] = deque()
    try:
        for _ in range(RENDER_PROCESSES):
            item = next(prepared, None)
            if item is None:
                break
            filename, html = item
            pending.append((filename, executor.submit(renderer, html)))
        with zipfile.ZipFile(tmp_path, "w", zipfile.ZIP_DEFLATED) as archive:
            while pending:
                filename, future = pending.popleft()
                try:
                    content, _pages = future.result(timeout=_remaining(deadline))
                except FutureTimeoutError as error:
                    raise _JobTimeout() from error
                archive.writestr(filename, content)
                job.progress_done += 1
                session.add(job)
                session.commit()
                item = next(prepared, None)
                if item is not None:
                    next_filename, html = item
                    pending.append((next_filename, executor.submit(renderer, html)))
    finally:
        executor.shutdown(wait=False, cancel_futures=True)


def _render_merged(
    views: list[tuple[export_service.ExportCandidate, PayslipView]],
    *,
    job: PayrollExport,
    tmp_path: Path,
    session: Session,
    deadline: datetime,
    render_merged: Callable[[list[PayslipView]], tuple[bytes, int]] | None = None,
) -> None:
    """Render all payslips into one PDF; one page per employee by default."""
    renderer = render_merged or payslip_service.render_merged_payslip_pdf
    executor = ProcessPoolExecutor(max_workers=1)
    try:
        future = executor.submit(renderer, [view for _candidate, view in views])
        try:
            content, _pages = future.result(timeout=_remaining(deadline))
        except FutureTimeoutError as error:
            raise _JobTimeout() from error
    finally:
        executor.shutdown(wait=False, cancel_futures=True)
    tmp_path.write_bytes(content)
    job.progress_done = job.progress_total
    session.add(job)
    session.commit()


def _artifact_name(job: PayrollExport) -> str:
    extension = (
        "zip" if job.export_type is PayrollExportType.PAYSLIP_ZIP else "pdf"
    )
    return f"{job.id}.{extension}"


def process_job(
    session: Session, job: PayrollExport, exports_dir: Path
) -> None:
    """Render one claimed job to completion or a permanent failure."""
    target = exports_dir / _artifact_name(job)
    tmp_path = exports_dir / f".{job.id}.tmp"
    try:
        if free_disk_bytes(exports_dir) < export_service.MIN_FREE_DISK_BYTES:
            raise JobFailure(PayrollErrorCode.INSUFFICIENT_DISK)
        if job.export_type not in export_service.BATCH_EXPORT_TYPES:
            raise JobFailure(PayrollErrorCode.ARTIFACT_WRITE_FAILED)
        source, month_row = export_service.job_source(session, job)
        candidates = export_service.job_candidates(
            session, job, source=source, month_row=month_row
        )
        views = _build_views(
            session,
            job=job,
            source=source,
            month_row=month_row,
            candidates=candidates,
        )
        deadline = _deadline(job)
        tmp_path.unlink(missing_ok=True)
        try:
            if job.export_type is PayrollExportType.PAYSLIP_ZIP:
                _render_zip(
                    views,
                    job=job,
                    tmp_path=tmp_path,
                    session=session,
                    deadline=deadline,
                )
            else:
                _render_merged(
                    views,
                    job=job,
                    tmp_path=tmp_path,
                    session=session,
                    deadline=deadline,
                )
            _remaining(deadline)
            size = tmp_path.stat().st_size
            if size > export_service.MAX_ARTIFACT_BYTES:
                raise JobFailure(PayrollErrorCode.ARTIFACT_WRITE_FAILED)
            os.replace(tmp_path, target)
            os.chmod(target, 0o600)
        except BaseException:
            tmp_path.unlink(missing_ok=True)
            target.unlink(missing_ok=True)
            raise

        now = get_datetime_utc()
        job.status = PayrollExportStatus.SUCCEEDED
        job.artifact_path = target.name
        job.artifact_size = size
        job.finished_at = now
        job.expires_at = now + export_service.EXPORT_TTL
        job.progress_done = job.progress_total
        job.error_code = None
        job.error_message = None
        session.add(job)
        session.commit()
    except DomainError as error:
        session.rollback()
        job = session.get(PayrollExport, job.id) or job
        _fail_row(job, PayrollErrorCode(error.code), get_datetime_utc())
        session.add(job)
        session.commit()
    except JobFailure as error:
        session.rollback()
        job = session.get(PayrollExport, job.id) or job
        _fail_row(job, error.code, get_datetime_utc())
        session.add(job)
        session.commit()
    except Exception:
        logger.exception("Payroll export job %s failed while rendering", job.id)
        session.rollback()
        job = session.get(PayrollExport, job.id) or job
        _fail_row(job, PayrollErrorCode.ARTIFACT_WRITE_FAILED, get_datetime_utc())
        session.add(job)
        session.commit()


def process_next_job(session: Session, exports_dir: Path) -> bool:
    """Claim and process one queued job; returns whether a job was claimed."""
    job = claim_next_job(session)
    if job is None:
        return False
    process_job(session, job, exports_dir)
    return True


def expire_artifacts(
    session: Session,
    exports_dir: Path,
    *,
    now: datetime | None = None,
) -> int:
    """Delete expired artifacts and mark their jobs ``expired``."""
    current = now or get_datetime_utc()
    rows = list(
        session.exec(
            select(PayrollExport).where(
                col(PayrollExport.status) == PayrollExportStatus.SUCCEEDED,
                col(PayrollExport.expires_at) <= current,
            )
        ).all()
    )
    for job in rows:
        path = export_service.safe_artifact_path(exports_dir, job.artifact_path)
        if path is not None:
            path.unlink(missing_ok=True)
        job.status = PayrollExportStatus.EXPIRED
        job.artifact_deleted_at = current
        session.add(job)
    session.commit()
    return len(rows)


def remove_orphan_files(
    session: Session,
    exports_dir: Path,
    *,
    now: datetime | None = None,
) -> int:
    """Remove files with no job row and ``.tmp`` leftovers older than one hour."""
    current = now or get_datetime_utc()
    known = {
        path
        for path in session.exec(
            select(PayrollExport.artifact_path).where(
                col(PayrollExport.artifact_path).is_not(None)
            )
        ).all()
        if path is not None
    }
    removed = 0
    for path in exports_dir.iterdir():
        if not path.is_file() or path.name in known:
            continue
        if path.name.startswith(".") and path.name.endswith(".tmp"):
            modified = datetime.fromtimestamp(path.stat().st_mtime, tz=UTC)
            if modified >= current - TMP_MAX_AGE:
                continue
        path.unlink(missing_ok=True)
        removed += 1
    return removed


def housekeeping(
    session: Session,
    exports_dir: Path,
    *,
    now: datetime | None = None,
) -> tuple[int, int, int]:
    """Fail timed-out jobs, expire artifacts, and clean orphan files."""
    current = now or get_datetime_utc()
    timed_out = fail_timed_out_jobs(session, now=current)
    expired = expire_artifacts(session, exports_dir, now=current)
    orphans = remove_orphan_files(session, exports_dir, now=current)
    return timed_out, expired, orphans


def run_worker(
    *,
    poll_seconds: float = DEFAULT_POLL_SECONDS,
    exports_dir: Path | None = None,
    stop_event: threading.Event | None = None,
    max_polls: int | None = None,
    recover: bool = True,
) -> None:
    """Run the polling loop until stopped or ``max_polls`` cycles elapse."""
    directory = exports_dir or exports_dir_from_env()
    ensure_exports_dir(directory)
    free_bytes = free_disk_bytes(directory)
    if free_bytes < export_service.MIN_FREE_DISK_BYTES:
        logger.warning(
            "Payroll worker export volume has %.1f GiB free; jobs will fail "
            "with insufficient_disk.",
            free_bytes / 1024**3,
        )
    if recover:
        with Session(engine) as session:
            recovered = recover_running_jobs(session)
            if recovered:
                logger.warning(
                    "Marked %d interrupted payroll export jobs worker_lost",
                    recovered,
                )

    stop = stop_event or threading.Event()
    logger.info(
        "Payroll worker started: exports_dir=%s poll_seconds=%s",
        directory,
        poll_seconds,
    )
    polls = 0
    next_housekeeping = time.monotonic() + HOUSEKEEPING_SECONDS
    while not stop.is_set():
        processed = False
        try:
            with Session(engine) as session:
                processed = process_next_job(session, directory)
                if time.monotonic() >= next_housekeeping:
                    housekeeping(session, directory)
                    next_housekeeping = time.monotonic() + HOUSEKEEPING_SECONDS
        except Exception:
            # The database may still be starting; keep the process alive and
            # retry on the next cycle. Claimed jobs are recovered as
            # worker_lost on the next startup if this process dies.
            logger.exception("Payroll worker cycle failed; retrying")

        polls += 1
        if max_polls is not None and polls >= max_polls:
            break
        if processed:
            continue
        stop.wait(poll_seconds)


def main() -> None:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    stop = threading.Event()

    def _request_stop(signum: int, _frame: object) -> None:
        logger.info("Payroll worker received signal %s; stopping", signum)
        stop.set()

    signal.signal(signal.SIGINT, _request_stop)
    signal.signal(signal.SIGTERM, _request_stop)

    run_worker(stop_event=stop)


if __name__ == "__main__":
    main()
