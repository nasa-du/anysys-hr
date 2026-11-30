"""Payroll export worker contract (spec 10.7 and 18.7).

Seam: ``app.worker.main`` job claiming, rendering, and housekeeping. The tests
drive real jobs created through the public export API and the real calculation
path, so source pinning, selection, ZIP member naming, merged PDF pages, TTL,
disk guards, write failures, restart recovery, and path safety are the same
code paths production uses.
"""

from __future__ import annotations

import os
import re
import uuid
import zipfile
import zlib
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from app.core.config import settings
from app.core.db import engine
from app.enums import PayrollExportStatus
from app.models import PayrollExport, get_datetime_utc
from app.services.payroll import exports as export_service
from app.services.payroll import payslips as payslip_service
from app.worker import main as worker
from tests.payroll.calc_fixtures import (
    add_monthly_inputs,
    create_config_bundle,
    create_scope_employee,
    lock_attendance,
)
from tests.utils.payroll_factories import create_payroll_export

MONTH = "2026-09"
MONTH_DATE = date(2026, 9, 1)
API = f"{settings.API_V1_STR}/payroll"


def _url(path: str) -> str:
    return f"{API}{path}"


def _create_preview_job(
    client: TestClient,
    headers: dict[str, str],
    company_id: uuid.UUID,
    *,
    export_type: str = "payslip_zip",
    employee_ids: list[uuid.UUID] | None = None,
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "company_id": str(company_id),
        "month": MONTH,
        "export_type": export_type,
        "mode": "preview",
    }
    if employee_ids is not None:
        body["employee_ids"] = [str(employee_id) for employee_id in employee_ids]
    response = client.post(_url("/exports/"), headers=headers, json=body)
    assert response.status_code == 202, response.text
    return response.json()


def _calculate(
    client: TestClient,
    headers: dict[str, str],
    company_id: uuid.UUID,
) -> Any:
    return client.post(
        _url(f"/months/{MONTH}/calculate"),
        headers=headers,
        params={"company_id": str(company_id)},
    )


def _action(
    client: TestClient,
    headers: dict[str, str],
    action: str,
    *,
    company_id: uuid.UUID,
) -> Any:
    return client.post(
        _url(f"/months/{MONTH}/{action}"),
        headers=headers,
        params={"company_id": str(company_id)},
    )


def _refresh(db: Session, job_id: uuid.UUID) -> PayrollExport:
    db.expire_all()
    job = db.get(PayrollExport, job_id)
    assert job is not None
    return job


@dataclass(frozen=True)
class WorkerFixture:
    company_id: uuid.UUID
    employee_ids: list[uuid.UUID]
    employee_nos: list[str]


@pytest.fixture
def workbench(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> Iterator[WorkerFixture]:
    bundle = create_config_bundle(db)
    employees = [
        create_scope_employee(
            db,
            bundle,
            employee_no="E0001",
            employee_name="张三",
            hire_date=date(2025, 1, 1),
        ),
        create_scope_employee(
            db,
            bundle,
            employee_no="E0002",
            employee_name="李四",
            hire_date=date(2025, 1, 1),
        ),
        create_scope_employee(
            db,
            bundle,
            employee_no="E0003",
            employee_name="赵/六",
            hire_date=date(2025, 1, 1),
        ),
    ]
    add_monthly_inputs(
        db,
        company_id=bundle.company.id,
        month=MONTH_DATE,
        employees=employees,
    )
    lock_attendance(db, company=bundle.company, month=MONTH_DATE, employees=employees)
    response = _calculate(client, superuser_token_headers, bundle.company.id)
    assert response.status_code == 200, response.text
    yield WorkerFixture(
        company_id=bundle.company.id,
        employee_ids=[employee.id for employee in employees],
        employee_nos=[employee.employee_no for employee in employees],
    )


def _pdf_font_names(pdf: bytes) -> set[str]:
    names: set[str] = set()
    for match in re.finditer(rb"stream\r?\n(.*?)\r?\nendstream", pdf, re.S):
        try:
            payload = zlib.decompress(match.group(1))
        except zlib.error:
            continue
        names.update(
            name.decode("latin-1")
            for name in re.findall(rb"/FontName /([^\s/]+)", payload)
        )
    return names


def _pdf_page_count(pdf: bytes) -> int:
    """Count page objects, including those inside compressed object streams."""
    count = len(re.findall(rb"/Type\s*/Page\b", pdf))
    for match in re.finditer(rb"stream\r?\n(.*?)\r?\nendstream", pdf, re.S):
        try:
            payload = zlib.decompress(match.group(1))
        except zlib.error:
            continue
        count += len(re.findall(rb"/Type\s*/Page\b", payload))
    return count


def test_claim_uses_for_update_skip_locked(db: Session) -> None:
    from tests.utils.factories import create_company

    company = create_company(db)
    first = create_payroll_export(
        db,
        company=company,
        month=MONTH_DATE,
        status=PayrollExportStatus.QUEUED,
    )
    second = create_payroll_export(
        db,
        company=company,
        month=MONTH_DATE,
        status=PayrollExportStatus.QUEUED,
    )
    with Session(engine) as session_one, Session(engine) as session_two:
        claimed_one = worker.claim_next_job(session_one)
        claimed_two = worker.claim_next_job(session_two)
    assert claimed_one is not None and claimed_two is not None
    assert {claimed_one.id, claimed_two.id} == {first.id, second.id}
    assert claimed_one.status is PayrollExportStatus.RUNNING
    assert claimed_two.status is PayrollExportStatus.RUNNING


def test_zip_job_renders_sanitized_members_with_progress(
    client: TestClient,
    superuser_token_headers: dict[str, str],
    workbench: WorkerFixture,
    db: Session,
    tmp_path: Path,
) -> None:
    exports_dir = tmp_path / "exports"
    exports_dir.mkdir()
    created = _create_preview_job(
        client, superuser_token_headers, workbench.company_id
    )

    assert worker.process_next_job(db, exports_dir) is True

    job = _refresh(db, uuid.UUID(created["id"]))
    assert job.status is PayrollExportStatus.SUCCEEDED
    assert job.progress_done == 3
    assert job.progress_total == 3
    assert job.employee_count == 3
    assert job.error_code is None
    assert job.artifact_path == f"{job.id}.zip"
    assert job.finished_at is not None
    assert job.expires_at == job.finished_at + export_service.EXPORT_TTL
    target = exports_dir / job.artifact_path
    assert target.is_file()
    assert job.artifact_size == target.stat().st_size
    assert oct(target.stat().st_mode & 0o777) == oct(0o600)

    with zipfile.ZipFile(target) as archive:
        names = archive.namelist()
        assert names == [
            "工资条-2026-09-E0001-张三.pdf",
            "工资条-2026-09-E0002-李四.pdf",
            "工资条-2026-09-E0003-赵-六.pdf",
        ]
        for name in names:
            assert archive.read(name).startswith(b"%PDF-")

    # The artifact is downloadable through the authenticated endpoint.
    env_key = "PAYROLL_EXPORTS_DIR"
    previous = os.environ.get(env_key)
    os.environ[env_key] = str(exports_dir)
    try:
        response = client.get(
            _url(f"/exports/{job.id}/download"), headers=superuser_token_headers
        )
        assert response.status_code == 200, response.text
        assert response.content == target.read_bytes()
        assert response.headers["content-type"] == "application/zip"
    finally:
        if previous is None:
            os.environ.pop(env_key, None)
        else:
            os.environ[env_key] = previous


def test_explicit_subset_renders_only_checked_employees(
    client: TestClient,
    superuser_token_headers: dict[str, str],
    workbench: WorkerFixture,
    db: Session,
    tmp_path: Path,
) -> None:
    exports_dir = tmp_path / "exports"
    exports_dir.mkdir()
    created = _create_preview_job(
        client,
        superuser_token_headers,
        workbench.company_id,
        employee_ids=[workbench.employee_ids[2]],
    )
    assert worker.process_next_job(db, exports_dir) is True
    job = _refresh(db, uuid.UUID(created["id"]))
    assert job.status is PayrollExportStatus.SUCCEEDED
    with zipfile.ZipFile(exports_dir / f"{job.id}.zip") as archive:
        assert archive.namelist() == ["工资条-2026-09-E0003-赵-六.pdf"]


def test_merged_job_is_one_pdf_with_one_page_per_employee(
    client: TestClient,
    superuser_token_headers: dict[str, str],
    workbench: WorkerFixture,
    db: Session,
    tmp_path: Path,
) -> None:
    exports_dir = tmp_path / "exports"
    exports_dir.mkdir()
    created = _create_preview_job(
        client,
        superuser_token_headers,
        workbench.company_id,
        export_type="payslip_merged",
    )
    assert worker.process_next_job(db, exports_dir) is True
    job = _refresh(db, uuid.UUID(created["id"]))
    assert job.status is PayrollExportStatus.SUCCEEDED
    assert job.progress_done == 3
    content = (exports_dir / f"{job.id}.pdf").read_bytes()
    assert content.startswith(b"%PDF-")
    assert _pdf_page_count(content) == 3
    fonts = _pdf_font_names(content)
    assert any("PayrollSans" in name for name in fonts)
    assert not any("YaHei" in name or "SimSun" in name for name in fonts)


def test_official_job_renders_from_the_paid_snapshot(
    client: TestClient,
    superuser_token_headers: dict[str, str],
    workbench: WorkerFixture,
    db: Session,
    tmp_path: Path,
) -> None:
    assert (
        _action(
            client, superuser_token_headers, "confirm", company_id=workbench.company_id
        ).status_code
        == 200
    )
    assert (
        _action(
            client, superuser_token_headers, "pay", company_id=workbench.company_id
        ).status_code
        == 200
    )
    exports_dir = tmp_path / "exports"
    exports_dir.mkdir()
    response = client.post(
        _url("/exports/"),
        headers=superuser_token_headers,
        json={
            "company_id": str(workbench.company_id),
            "month": MONTH,
            "export_type": "payslip_zip",
            "mode": "official",
        },
    )
    assert response.status_code == 202, response.text
    job_id = uuid.UUID(response.json()["id"])
    assert worker.process_next_job(db, exports_dir) is True
    job = _refresh(db, job_id)
    assert job.status is PayrollExportStatus.SUCCEEDED
    assert job.snapshot_id is not None
    assert job.calc_run_id is None
    with zipfile.ZipFile(exports_dir / f"{job.id}.zip") as archive:
        pdf = archive.read("工资条-2026-09-E0001-张三.pdf")
    assert pdf.startswith(b"%PDF-")


def test_preview_source_change_fails_without_retry(
    client: TestClient,
    superuser_token_headers: dict[str, str],
    workbench: WorkerFixture,
    db: Session,
    tmp_path: Path,
) -> None:
    exports_dir = tmp_path / "exports"
    exports_dir.mkdir()
    created = _create_preview_job(
        client, superuser_token_headers, workbench.company_id
    )
    recalculated = _calculate(client, superuser_token_headers, workbench.company_id)
    assert recalculated.status_code == 200, recalculated.text

    assert worker.process_next_job(db, exports_dir) is True
    job = _refresh(db, uuid.UUID(created["id"]))
    assert job.status is PayrollExportStatus.FAILED
    assert job.error_code == "source_changed"
    assert job.artifact_path is None
    assert list(exports_dir.glob("*")) == []
    # A failed job is not re-queued by another cycle.
    assert worker.process_next_job(db, exports_dir) is False


def test_disk_guard_fails_the_job(
    client: TestClient,
    superuser_token_headers: dict[str, str],
    workbench: WorkerFixture,
    db: Session,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    exports_dir = tmp_path / "exports"
    exports_dir.mkdir()
    created = _create_preview_job(
        client, superuser_token_headers, workbench.company_id
    )
    monkeypatch.setattr(worker, "free_disk_bytes", lambda _path: 0)
    assert worker.process_next_job(db, exports_dir) is True
    job = _refresh(db, uuid.UUID(created["id"]))
    assert job.status is PayrollExportStatus.FAILED
    assert job.error_code == "insufficient_disk"
    assert list(exports_dir.glob("*")) == []


def test_artifact_size_limit_fails_and_leaves_no_file(
    client: TestClient,
    superuser_token_headers: dict[str, str],
    workbench: WorkerFixture,
    db: Session,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    exports_dir = tmp_path / "exports"
    exports_dir.mkdir()
    created = _create_preview_job(
        client, superuser_token_headers, workbench.company_id
    )
    monkeypatch.setattr(export_service, "MAX_ARTIFACT_BYTES", 1)
    assert worker.process_next_job(db, exports_dir) is True
    job = _refresh(db, uuid.UUID(created["id"]))
    assert job.status is PayrollExportStatus.FAILED
    assert job.error_code == "artifact_write_failed"
    assert list(exports_dir.glob("*")) == []


def test_restart_and_timeout_mark_running_jobs_worker_lost(db: Session) -> None:
    now = get_datetime_utc()
    running = create_payroll_export(
        db,
        month=MONTH_DATE,
        status=PayrollExportStatus.RUNNING,
        started_at=now - timedelta(minutes=1),
    )
    assert worker.recover_running_jobs(db, now=now) == 1
    db.refresh(running)
    assert running.status is PayrollExportStatus.FAILED
    assert running.error_code == "worker_lost"
    assert running.finished_at is not None

    timed_out = create_payroll_export(
        db,
        month=MONTH_DATE,
        status=PayrollExportStatus.RUNNING,
        started_at=now - timedelta(minutes=11),
    )
    fresh = create_payroll_export(
        db,
        month=MONTH_DATE,
        status=PayrollExportStatus.RUNNING,
        started_at=now - timedelta(seconds=30),
    )
    assert worker.fail_timed_out_jobs(db, now=now) == 1
    db.refresh(timed_out)
    db.refresh(fresh)
    assert timed_out.status is PayrollExportStatus.FAILED
    assert timed_out.error_code == "worker_lost"
    assert fresh.status is PayrollExportStatus.RUNNING


def test_housekeeping_expires_artifacts_and_removes_orphans(
    db: Session, tmp_path: Path
) -> None:
    exports_dir = tmp_path / "exports"
    exports_dir.mkdir()
    now = get_datetime_utc()
    job = create_payroll_export(
        db,
        month=MONTH_DATE,
        status=PayrollExportStatus.SUCCEEDED,
        expires_at=now - timedelta(minutes=1),
        finished_at=now - timedelta(days=1),
        artifact_path="expired.zip",
        artifact_size=3,
    )
    (exports_dir / "expired.zip").write_bytes(b"old")
    orphan = exports_dir / "orphan.pdf"
    orphan.write_bytes(b"orphan")
    old_tmp = exports_dir / ".old.tmp"
    old_tmp.write_bytes(b"tmp")
    old_time = (now - timedelta(hours=2)).timestamp()
    os.utime(old_tmp, (old_time, old_time))

    timed_out, expired, orphans = worker.housekeeping(
        db, exports_dir, now=now
    )
    assert timed_out == 0
    assert expired == 1
    assert orphans == 2
    db.refresh(job)
    assert job.status is PayrollExportStatus.EXPIRED
    assert job.artifact_deleted_at is not None
    assert not (exports_dir / "expired.zip").exists()
    assert not orphan.exists()
    assert not old_tmp.exists()


def test_hard_timeout_fails_a_running_job_with_worker_lost(
    client: TestClient,
    superuser_token_headers: dict[str, str],
    workbench: WorkerFixture,
    db: Session,
    tmp_path: Path,
) -> None:
    exports_dir = tmp_path / "exports"
    exports_dir.mkdir()
    created = _create_preview_job(
        client, superuser_token_headers, workbench.company_id
    )
    job = _refresh(db, uuid.UUID(created["id"]))
    # Simulate a job whose 10-minute deadline has already passed.
    job.status = PayrollExportStatus.RUNNING
    job.started_at = get_datetime_utc() - timedelta(minutes=11)
    db.add(job)
    db.commit()

    worker.process_job(db, job, exports_dir)

    job = _refresh(db, job.id)
    assert job.status is PayrollExportStatus.FAILED
    assert job.error_code == "worker_lost"
    assert list(exports_dir.glob("*")) == []


def test_chinese_filename_matches_the_sanitized_member() -> None:
    filename, ascii_filename = payslip_service.payslip_filename(
        date(2026, 9, 1), employee_no="E/0001", employee_name="../张 三"
    )
    assert "/" not in filename
    assert ".." not in filename
    assert "\x00" not in filename
    assert filename.startswith("工资条-2026-09-E-0001-")
    assert ascii_filename == "payslip-2026-09-E-0001.pdf"


def test_run_worker_processes_a_job_and_stops(
    client: TestClient,
    superuser_token_headers: dict[str, str],
    workbench: WorkerFixture,
    db: Session,
    tmp_path: Path,
) -> None:
    exports_dir = tmp_path / "exports"
    created = _create_preview_job(
        client, superuser_token_headers, workbench.company_id
    )
    worker.run_worker(
        exports_dir=exports_dir,
        poll_seconds=0,
        max_polls=1,
        recover=False,
    )
    job = _refresh(db, uuid.UUID(created["id"]))
    assert job.status is PayrollExportStatus.SUCCEEDED
    assert (exports_dir / f"{job.id}.zip").is_file()


def test_merged_render_embeds_one_font_and_one_page_per_employee() -> None:
    views = [
        payslip_service.PayslipView(
            mode="preview",
            company_name="测试公司",
            month_label="2026-09",
            employee_name=f"员工{index}",
            employee_no=f"E{index:04d}",
            dept_name="生产部",
            position_name="操作工",
            month_status_label="已核算",
            payment_date=None,
            needs_recalc=False,
            latest_run_failed=False,
            groups=[],
            summary=[],
            generated_at="2026-10-01 10:00:00",
        )
        for index in range(1, 4)
    ]
    content, pages = payslip_service.render_merged_payslip_pdf(views)
    assert pages == 3
    assert content.startswith(b"%PDF-")
    fonts = _pdf_font_names(content)
    families = {name.split("+")[-1] for name in fonts}
    assert "PayrollSans" in families
    # Regular and Bold of the one vendored family; no fallback fonts.
    assert families <= {"PayrollSans", "PayrollSans-Bold"}
