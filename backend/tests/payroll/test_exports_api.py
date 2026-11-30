"""Batch export job contract (spec 10.3, 10.7–10.8, and 12.3.15).

Seam: ``/api/v1/payroll/exports``. Creation pins one data source, applies the
payroll-list filter or an explicit employee subset, rejects zero matches and
more than 1000 employees, and returns an identical queued/running job instead
of creating a duplicate. The list is the export audit; detail and download
cover 404/409/410 and the download counter. Artifact rendering itself is
covered by the worker tests.
"""

from __future__ import annotations

import os
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import unquote

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, col, select

from app.core.config import settings
from app.enums import PayrollExportStatus, PayrollExportType
from app.models import Department, Employee, PayrollExport, get_datetime_utc
from app.services.payroll import exports as export_service
from tests.payroll.calc_fixtures import (
    add_monthly_inputs,
    create_config_bundle,
    create_scope_employee,
    lock_attendance,
)
from tests.utils.factories import create_company, create_department
from tests.utils.payroll_factories import create_payroll_export

MONTH = "2026-09"
MONTH_DATE = date(2026, 9, 1)
API = f"{settings.API_V1_STR}/payroll"


def _url(path: str) -> str:
    return f"{API}{path}"


def _detail(response: Any) -> dict[str, Any]:
    return response.json()["detail"]


def _create(
    client: TestClient,
    headers: dict[str, str],
    payload: dict[str, Any],
) -> Any:
    return client.post(_url("/exports/"), headers=headers, json=payload)


def _list(
    client: TestClient,
    headers: dict[str, str],
    company_id: uuid.UUID,
    **params: Any,
) -> Any:
    return client.get(
        _url("/exports/"),
        headers=headers,
        params={"company_id": str(company_id), **params},
    )


def _download(
    client: TestClient, headers: dict[str, str], job_id: uuid.UUID
) -> Any:
    return client.get(_url(f"/exports/{job_id}/download"), headers=headers)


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


def _jobs(db: Session, company_id: uuid.UUID) -> list[PayrollExport]:
    db.expire_all()
    return list(
        db.exec(
            select(PayrollExport)
            .where(col(PayrollExport.company_id) == company_id)
            .order_by(col(PayrollExport.created_at).asc())
        ).all()
    )


@dataclass(frozen=True)
class ExportFixture:
    company_id: uuid.UUID
    child: Department
    grandchild: Department
    employees: list[Employee]


@pytest.fixture
def workbench(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> Iterator[ExportFixture]:
    bundle = create_config_bundle(db)
    child = create_department(
        db, company=bundle.company, parent=bundle.department, dept_name="一车间"
    )
    grandchild = create_department(
        db, company=bundle.company, parent=child, dept_name="一组"
    )
    employees = [
        create_scope_employee(
            db,
            bundle,
            employee_no="E0001",
            employee_name="张三",
            dept=grandchild,
            hire_date=date(2025, 1, 1),
        ),
        create_scope_employee(
            db,
            bundle,
            employee_no="E0002",
            employee_name="李四",
            dept=child,
            hire_date=date(2025, 1, 1),
        ),
        create_scope_employee(
            db,
            bundle,
            employee_no="E0003",
            employee_name="王五",
            dept=bundle.department,
            hire_date=date(2025, 1, 1),
        ),
        create_scope_employee(
            db,
            bundle,
            employee_no="E0004",
            employee_name="赵六",
            dept=bundle.department,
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
    yield ExportFixture(
        company_id=bundle.company.id,
        child=child,
        grandchild=grandchild,
        employees=employees,
    )


def _preview_payload(
    company_id: uuid.UUID,
    *,
    export_type: str = "payslip_zip",
    **overrides: Any,
) -> dict[str, Any]:
    return {
        "company_id": str(company_id),
        "month": MONTH,
        "export_type": export_type,
        "mode": "preview",
        **overrides,
    }


def test_all_export_endpoints_require_login(
    client: TestClient, workbench: ExportFixture
) -> None:
    job_id = uuid.uuid4()
    assert _create(client, {}, _preview_payload(workbench.company_id)).status_code == 401
    assert _list(client, {}, workbench.company_id).status_code == 401
    assert (
        client.get(_url(f"/exports/{job_id}"), headers={}).status_code == 401
    )
    assert _download(client, {}, job_id).status_code == 401


def test_preview_creation_pins_the_successful_run(
    client: TestClient,
    superuser_token_headers: dict[str, str],
    workbench: ExportFixture,
    db: Session,
) -> None:
    response = _create(
        client,
        superuser_token_headers,
        _preview_payload(workbench.company_id, export_type="payslip_merged"),
    )
    assert response.status_code == 202, response.text
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    assert body["status"] == "queued"
    assert body["format"] == "pdf"
    assert body["mode"] == "preview"
    assert body["export_type"] == "payslip_merged"
    assert body["month"] == MONTH
    assert body["employee_count"] == 4
    assert body["progress_done"] == 0
    assert body["progress_total"] == 4
    assert body["source"]["kind"] == "calc_run"
    assert body["source"]["calc_run_id"] is not None
    assert body["source"]["snapshot_id"] is None
    assert body["source"]["month_status_at_creation"] == "calculated"
    assert body["filter"] == {}
    assert body["filter_hash"] is not None and len(body["filter_hash"]) == 64
    assert body["operator_name"]
    assert body["template_version"] == "payslip-v1"
    assert body["artifact_available"] is False
    assert body["expires_at"] is None
    assert body["download_count"] == 0

    (job,) = _jobs(db, workbench.company_id)
    assert job.export_type is PayrollExportType.PAYSLIP_MERGED
    assert job.status is PayrollExportStatus.QUEUED


def test_official_creation_pins_the_latest_paid_snapshot(
    client: TestClient,
    superuser_token_headers: dict[str, str],
    workbench: ExportFixture,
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
    response = _create(
        client,
        superuser_token_headers,
        {
            "company_id": str(workbench.company_id),
            "month": MONTH,
            "export_type": "payslip_zip",
            "mode": "official",
        },
    )
    assert response.status_code == 202, response.text
    body = response.json()
    assert body["source"]["kind"] == "snapshot"
    assert body["source"]["snapshot_version"] == 1
    assert body["source"]["snapshot_id"] is not None
    assert body["source"]["calc_run_id"] is None
    assert body["source"]["month_status_at_creation"] == "paid"
    assert body["employee_count"] == 4

    preview = _create(
        client,
        superuser_token_headers,
        _preview_payload(workbench.company_id),
    )
    assert preview.status_code == 409
    assert _detail(preview)["code"] == "month_not_previewable"


def test_creation_rejects_unavailable_modes_and_records_failed_audit(
    client: TestClient,
    superuser_token_headers: dict[str, str],
    workbench: ExportFixture,
    db: Session,
) -> None:
    official = _create(
        client,
        superuser_token_headers,
        {
            "company_id": str(workbench.company_id),
            "month": MONTH,
            "export_type": "payslip_zip",
            "mode": "official",
        },
    )
    assert official.status_code == 409
    assert _detail(official)["code"] == "no_paid_snapshot"

    empty_company = create_company(db)
    no_run = _create(
        client,
        superuser_token_headers,
        _preview_payload(empty_company.id),
    )
    assert no_run.status_code == 409
    assert _detail(no_run)["code"] == "no_successful_run"

    audits = _jobs(db, workbench.company_id)
    assert len(audits) == 1
    assert audits[0].status is PayrollExportStatus.FAILED
    assert audits[0].error_code == "no_paid_snapshot"
    assert audits[0].employee_count == 0
    no_run_audits = _jobs(db, empty_company.id)
    assert len(no_run_audits) == 1
    assert no_run_audits[0].error_code == "no_successful_run"


def test_filter_uses_frozen_department_paths_and_keyword(
    client: TestClient,
    superuser_token_headers: dict[str, str],
    workbench: ExportFixture,
) -> None:
    by_department = _create(
        client,
        superuser_token_headers,
        _preview_payload(
            workbench.company_id, filter={"dept_id": str(workbench.child.id)}
        ),
    )
    assert by_department.status_code == 202, by_department.text
    body = by_department.json()
    assert body["employee_count"] == 2
    assert body["filter"] == {"dept_id": str(workbench.child.id)}

    by_grandchild = _create(
        client,
        superuser_token_headers,
        _preview_payload(
            workbench.company_id, filter={"dept_id": str(workbench.grandchild.id)}
        ),
    )
    assert by_grandchild.status_code == 202, by_grandchild.text
    assert by_grandchild.json()["employee_count"] == 1

    by_keyword = _create(
        client,
        superuser_token_headers,
        _preview_payload(workbench.company_id, filter={"keyword": "张"}),
    )
    assert by_keyword.status_code == 202, by_keyword.text
    assert by_keyword.json()["employee_count"] == 1

    by_position = _create(
        client,
        superuser_token_headers,
        _preview_payload(
            workbench.company_id,
            filter={"position_id": str(workbench.employees[0].position_id)},
        ),
    )
    assert by_position.status_code == 202, by_position.text
    assert by_position.json()["employee_count"] == 4


def test_explicit_employee_subset_and_scope_errors(
    client: TestClient,
    superuser_token_headers: dict[str, str],
    workbench: ExportFixture,
) -> None:
    requested = [workbench.employees[2].id, workbench.employees[0].id]
    response = _create(
        client,
        superuser_token_headers,
        _preview_payload(
            workbench.company_id,
            employee_ids=[str(employee_id) for employee_id in requested],
        ),
    )
    assert response.status_code == 202, response.text
    body = response.json()
    assert body["employee_count"] == 2
    assert set(body["filter"]["employee_ids"]) == {
        str(employee_id) for employee_id in requested
    }

    zero = _create(
        client,
        superuser_token_headers,
        _preview_payload(workbench.company_id, filter={"keyword": "不存在"}),
    )
    assert zero.status_code == 409
    assert _detail(zero)["code"] == "no_matching_employees"

    outsider = _create(
        client,
        superuser_token_headers,
        _preview_payload(
            workbench.company_id, employee_ids=[str(uuid.uuid4())]
        ),
    )
    assert outsider.status_code == 409
    assert _detail(outsider)["code"] == "employee_not_in_scope"

    both = _create(
        client,
        superuser_token_headers,
        _preview_payload(
            workbench.company_id,
            filter={"keyword": "张"},
            employee_ids=[str(workbench.employees[0].id)],
        ),
    )
    assert both.status_code == 422


def test_unknown_filter_keys_are_rejected(
    client: TestClient,
    superuser_token_headers: dict[str, str],
    workbench: ExportFixture,
) -> None:
    response = _create(
        client,
        superuser_token_headers,
        _preview_payload(
            workbench.company_id,
            filter={"keyword": "张", "unexpected": "value"},
        ),
    )
    assert response.status_code == 422


def test_batch_ceiling_is_rejected(
    client: TestClient,
    superuser_token_headers: dict[str, str],
    workbench: ExportFixture,
    db: Session,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(export_service, "MAX_BATCH_EMPLOYEES", 3)
    response = _create(
        client,
        superuser_token_headers,
        _preview_payload(workbench.company_id),
    )
    assert response.status_code == 409
    assert _detail(response)["code"] == "batch_too_large"
    (audit,) = _jobs(db, workbench.company_id)
    assert audit.status is PayrollExportStatus.FAILED
    assert audit.error_code == "batch_too_large"


def test_identical_queued_job_is_returned_instead_of_duplicated(
    client: TestClient,
    superuser_token_headers: dict[str, str],
    workbench: ExportFixture,
    db: Session,
) -> None:
    payload = _preview_payload(workbench.company_id, filter={"keyword": "E000"})
    first = _create(client, superuser_token_headers, payload)
    assert first.status_code == 202, first.text
    second = _create(client, superuser_token_headers, payload)
    assert second.status_code == 200, second.text
    assert second.json()["id"] == first.json()["id"]
    assert len(_jobs(db, workbench.company_id)) == 1

    different_mode = _create(
        client,
        superuser_token_headers,
        {
            "company_id": str(workbench.company_id),
            "month": MONTH,
            "export_type": "payslip_zip",
            "mode": "official",
        },
    )
    assert different_mode.status_code == 409  # no paid snapshot yet
    different_filter = _create(
        client,
        superuser_token_headers,
        _preview_payload(workbench.company_id, filter={"keyword": "张"}),
    )
    assert different_filter.status_code == 202
    assert different_filter.json()["id"] != first.json()["id"]
    different_type = _create(
        client,
        superuser_token_headers,
        _preview_payload(workbench.company_id, export_type="payslip_merged"),
    )
    assert different_type.status_code == 202
    assert different_type.json()["id"] != first.json()["id"]


def test_list_is_the_audit_list_with_filters_and_pagination(
    client: TestClient,
    superuser_token_headers: dict[str, str],
    workbench: ExportFixture,
    db: Session,
) -> None:
    created = _create(
        client, superuser_token_headers, _preview_payload(workbench.company_id)
    )
    assert created.status_code == 202
    # A synchronous audit row is part of the same unified list.
    create_payroll_export(
        db,
        status=PayrollExportStatus.SUCCEEDED,
        company=None,
        company_id=workbench.company_id,
        month=MONTH_DATE,
        export_type=PayrollExportType.PAYROLL_DETAIL_XLSX,
        format="xlsx",
        employee_count=4,
    )

    response = _list(client, superuser_token_headers, workbench.company_id)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    body = response.json()
    assert body["count"] == 2
    assert len(body["data"]) == 2
    assert {row["export_type"] for row in body["data"]} == {
        "payslip_zip",
        "payroll_detail_xlsx",
    }
    assert created.json()["id"] in {row["id"] for row in body["data"]}

    by_type = _list(
        client,
        superuser_token_headers,
        workbench.company_id,
        export_type="payslip_zip",
    ).json()
    assert by_type["count"] == 1
    by_status = _list(
        client,
        superuser_token_headers,
        workbench.company_id,
        status="queued",
    ).json()
    assert by_status["count"] == 1
    by_month = _list(
        client, superuser_token_headers, workbench.company_id, month="2026-10"
    ).json()
    assert by_month["count"] == 0
    paged = _list(
        client,
        superuser_token_headers,
        workbench.company_id,
        skip=1,
        limit=1,
    ).json()
    assert paged["count"] == 2
    assert len(paged["data"]) == 1
    assert (
        _list(
            client,
            superuser_token_headers,
            workbench.company_id,
            limit=501,
        ).status_code
        == 422
    )
    assert (
        _list(
            client,
            superuser_token_headers,
            workbench.company_id,
            limit=500,
        ).status_code
        == 200
    )

    other_company = create_company(db)
    assert (
        _list(client, superuser_token_headers, other_company.id).json()["count"] == 0
    )


def test_detail_and_missing_job(
    client: TestClient,
    superuser_token_headers: dict[str, str],
    workbench: ExportFixture,
) -> None:
    created = _create(
        client, superuser_token_headers, _preview_payload(workbench.company_id)
    )
    job_id = created.json()["id"]
    detail = client.get(_url(f"/exports/{job_id}"), headers=superuser_token_headers)
    assert detail.status_code == 200, detail.text
    assert detail.json()["id"] == job_id
    assert detail.json()["employee_count"] == 4

    missing = client.get(
        _url(f"/exports/{uuid.uuid4()}"), headers=superuser_token_headers
    )
    assert missing.status_code == 404
    assert _detail(missing)["code"] == "export_job_not_found"


def test_download_state_errors(
    client: TestClient,
    superuser_token_headers: dict[str, str],
    workbench: ExportFixture,
    db: Session,
) -> None:
    queued = _create(
        client, superuser_token_headers, _preview_payload(workbench.company_id)
    ).json()
    not_ready = _download(client, superuser_token_headers, uuid.UUID(queued["id"]))
    assert not_ready.status_code == 409
    assert _detail(not_ready)["code"] == "export_not_ready"

    failed = create_payroll_export(
        db,
        company_id=workbench.company_id,
        status=PayrollExportStatus.FAILED,
        month=MONTH_DATE,
        mode="preview",
    )
    failed_response = _download(client, superuser_token_headers, failed.id)
    assert failed_response.status_code == 409
    assert _detail(failed_response)["code"] == "export_failed"

    expired = create_payroll_export(
        db,
        company_id=workbench.company_id,
        status=PayrollExportStatus.SUCCEEDED,
        month=MONTH_DATE,
        mode="preview",
        artifact_path=f"{uuid.uuid4()}.zip",
        expires_at=get_datetime_utc() - timedelta(minutes=1),
    )
    expired_response = _download(client, superuser_token_headers, expired.id)
    assert expired_response.status_code == 410
    assert _detail(expired_response)["code"] == "export_expired"

    missing = _download(client, superuser_token_headers, uuid.uuid4())
    assert missing.status_code == 404
    assert _detail(missing)["code"] == "export_job_not_found"


def test_download_streams_and_counts(
    client: TestClient,
    superuser_token_headers: dict[str, str],
    workbench: ExportFixture,
    db: Session,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    exports_dir = tmp_path / "exports"
    exports_dir.mkdir()
    monkeypatch.setenv("PAYROLL_EXPORTS_DIR", str(exports_dir))
    job = create_payroll_export(
        db,
        company_id=workbench.company_id,
        status=PayrollExportStatus.SUCCEEDED,
        month=MONTH_DATE,
        mode="preview",
        employee_count=4,
        artifact_path="artifact.zip",
        artifact_size=6,
        expires_at=get_datetime_utc() + timedelta(hours=24),
        template_version="payslip-v1",
    )
    (exports_dir / "artifact.zip").write_bytes(b"zipdata")

    response = _download(client, superuser_token_headers, job.id)
    assert response.status_code == 200, response.text
    assert response.content == b"zipdata"
    assert response.headers["content-type"] == "application/zip"
    assert response.headers["cache-control"] == "no-store"
    disposition = response.headers["content-disposition"]
    assert 'filename="payroll-slips-2026-09.zip"' in disposition
    assert unquote(disposition).endswith("工资条-2026-09.zip")

    db.expire_all()
    first = db.get(PayrollExport, job.id)
    assert first is not None
    assert first.download_count == 1
    assert first.last_downloaded_by is not None
    assert first.last_downloaded_by_name
    assert first.last_downloaded_at is not None

    assert _download(client, superuser_token_headers, job.id).status_code == 200
    db.expire_all()
    second = db.get(PayrollExport, job.id)
    assert second is not None
    assert second.download_count == 2


def test_download_rejects_a_path_outside_the_export_directory(
    client: TestClient,
    superuser_token_headers: dict[str, str],
    workbench: ExportFixture,
    db: Session,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    exports_dir = tmp_path / "exports"
    exports_dir.mkdir()
    monkeypatch.setenv("PAYROLL_EXPORTS_DIR", str(exports_dir))
    outside = tmp_path / "secret.zip"
    outside.write_bytes(b"secret")
    job = create_payroll_export(
        db,
        company_id=workbench.company_id,
        status=PayrollExportStatus.SUCCEEDED,
        month=MONTH_DATE,
        mode="preview",
        artifact_path=os.path.relpath(outside, exports_dir),
        expires_at=get_datetime_utc() + timedelta(hours=24),
    )
    response = _download(client, superuser_token_headers, job.id)
    assert response.status_code == 410
    assert b"secret" not in response.content
    assert _detail(response)["code"] == "export_expired"
