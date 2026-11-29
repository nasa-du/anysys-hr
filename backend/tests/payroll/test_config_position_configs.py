"""Position payroll assembly HTTP contract.

The seam is ``/api/v1/payroll/position-configs`` (spec sections 4.7, 5.5, 5.8,
5.9, and 12.3.4). Tests assert the left join over every company position,
unconfigured visibility, same-company active-reference validation, optimistic
locking, revision retention after deletion, and config-stale marking.
"""

import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from threading import Event
from typing import Any

from fastapi.testclient import TestClient
from sqlmodel import Session, select

from app.core.config import settings
from app.core.db import engine
from app.core.errors import DomainError
from app.enums import EmployeeStatus, PayrollMonthStatus
from app.models import PayrollConfigRevision, Position, PositionPayrollConfig, User
from app.schemas_payroll.position_configs import PositionConfigUpsert
from app.services.payroll import position_configs as position_config_service
from app.services.payroll.common import current_payroll_month
from tests.utils.factories import (
    create_company,
    create_department,
    create_employee,
    create_position,
)
from tests.utils.payroll_factories import (
    create_calc_scheme,
    create_composition_identity,
    create_payroll_month,
    create_position_assembly,
    create_workday_param,
)

POSITION_CONFIGS_URL = f"{settings.API_V1_STR}/payroll/position-configs/"


def config_url(position_id: uuid.UUID | str) -> str:
    return f"{POSITION_CONFIGS_URL}{position_id}"


def revisions_url(position_id: uuid.UUID | str) -> str:
    return f"{config_url(position_id)}/revisions/"


def revision_url(
    position_id: uuid.UUID | str, revision_id: uuid.UUID | str
) -> str:
    return f"{revisions_url(position_id)}{revision_id}"


def error_detail(response: Any) -> dict[str, Any]:
    return response.json()["detail"]


def shift_month(month: date, delta: int) -> date:
    index = month.year * 12 + month.month - 1 + delta
    return date(index // 12, index % 12 + 1, 1)


def create_references(
    db: Session,
    *,
    company: Any,
    workday_active: bool = True,
) -> dict[str, Any]:
    """Create the three reference rows without an assembly."""
    composition = create_composition_identity(db, company=company)
    scheme = create_calc_scheme(db, company=company)
    workday = create_workday_param(db, company=company, is_active=workday_active)
    return {
        "comp_id": composition.id,
        "comp_code": composition.comp_code,
        "comp_name": composition.comp_name,
        "calc_scheme_id": scheme.id,
        "calc_scheme_code": scheme.calc_code,
        "calc_scheme_name": scheme.calc_name,
        "workday_param_id": workday.id,
        "workday_code": workday.workday_code,
        "workday_name": workday.workday_name,
    }


def build_assembly(
    db: Session,
    *,
    company: Any,
    position: Position,
    workday_active: bool = True,
) -> dict[str, Any]:
    """Create the three references and the assembly row directly in the DB."""
    references = create_references(
        db, company=company, workday_active=workday_active
    )
    create_position_assembly(
        db,
        position=position,
        comp_id=references["comp_id"],
        calc_scheme_id=references["calc_scheme_id"],
        workday_param_id=references["workday_param_id"],
    )
    return references


def upsert_payload(
    *,
    comp_id: uuid.UUID,
    calc_scheme_id: uuid.UUID,
    workday_param_id: uuid.UUID,
    base_revision_no: int = 0,
    **overrides: Any,
) -> dict[str, Any]:
    return {
        "comp_id": str(comp_id),
        "calc_scheme_id": str(calc_scheme_id),
        "workday_param_id": str(workday_param_id),
        "base_revision_no": base_revision_no,
        **overrides,
    }


def test_position_config_endpoints_require_login(client: TestClient) -> None:
    position_id = uuid.uuid7()
    for method, url, kwargs in (
        (
            "get",
            POSITION_CONFIGS_URL,
            {"params": {"company_id": str(uuid.uuid7())}},
        ),
        ("get", config_url(position_id), {}),
        ("put", config_url(position_id), {"json": {}}),
        ("delete", config_url(position_id), {}),
        ("get", revisions_url(position_id), {}),
        ("get", revision_url(position_id, uuid.uuid7()), {}),
    ):
        response = getattr(client, method)(url, **kwargs)
        assert response.status_code == 401, (method, url, response.text)
        assert response.json() == {"detail": "未登录或登录状态已过期"}


def test_list_left_joins_every_position_with_counts_and_references(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    company = create_company(db, company_code="C-POS")
    other_company = create_company(db, company_code="C-OTHER")
    department = create_department(db, company=company)
    unconfigured = create_position(
        db,
        company=company,
        position_code="POS-B",
        position_name="司机",
        dept=department,
    )
    configured = create_position(
        db,
        company=company,
        position_code="POS-A",
        position_name="会计",
        dept=department,
    )
    inactive_position = create_position(
        db,
        company=company,
        position_code="POS-C",
        position_name="历史岗位",
        is_active=False,
    )
    other_position = create_position(db, company=other_company, position_code="POS-X")
    references = build_assembly(db, company=company, position=configured)
    build_assembly(db, company=company, position=inactive_position, workday_active=False)

    create_employee(db, dept=department, position=unconfigured, employee_no="E-1")
    create_employee(db, dept=department, position=unconfigured, employee_no="E-2")
    # Resigned employees stay in payroll scope through their resignation month.
    create_employee(
        db,
        dept=department,
        position=unconfigured,
        employee_no="E-3",
        status=EmployeeStatus.RESIGNED,
    )
    create_employee(db, dept=department, position=configured, employee_no="E-4")
    other_department = create_department(db, company=other_company)
    create_employee(
        db, dept=other_department, position=other_position, employee_no="E-5"
    )

    response = client.get(
        POSITION_CONFIGS_URL,
        headers=superuser_token_headers,
        params={"company_id": str(company.id), "limit": 500},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["count"] == 3
    assert [item["position_code"] for item in body["data"]] == [
        "POS-A",
        "POS-B",
        "POS-C",
    ]

    by_code = {item["position_code"]: item for item in body["data"]}

    configured_body = by_code["POS-A"]
    assert configured_body["position_id"] == str(configured.id)
    assert configured_body["position_name"] == "会计"
    assert configured_body["company_id"] == str(company.id)
    assert configured_body["position_is_active"] is True
    assert configured_body["configured"] is True
    assert configured_body["employee_count"] == 1
    assert configured_body["composition"] == {
        "id": str(references["comp_id"]),
        "code": references["comp_code"],
        "name": references["comp_name"],
        "is_active": True,
    }
    assert configured_body["calc_scheme"] == {
        "id": str(references["calc_scheme_id"]),
        "code": references["calc_scheme_code"],
        "name": references["calc_scheme_name"],
        "is_active": True,
    }
    assert configured_body["workday_param"] == {
        "id": str(references["workday_param_id"]),
        "code": references["workday_code"],
        "name": references["workday_name"],
        "is_active": True,
    }
    assert configured_body["note"] is None

    unconfigured_body = by_code["POS-B"]
    assert unconfigured_body["position_id"] == str(unconfigured.id)
    assert unconfigured_body["configured"] is False
    assert unconfigured_body["employee_count"] == 3
    assert unconfigured_body["composition"] is None
    assert unconfigured_body["calc_scheme"] is None
    assert unconfigured_body["workday_param"] is None
    assert unconfigured_body["revision_no"] == 0

    inactive_body = by_code["POS-C"]
    assert inactive_body["position_is_active"] is False
    assert inactive_body["workday_param"]["is_active"] is False

    assert str(other_position.id) not in by_code


def test_list_filters_by_keyword_configured_and_position_active(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    company = create_company(db)
    configured = create_position(
        db, company=company, position_code="POS-A", position_name="会计"
    )
    create_position(db, company=company, position_code="POS-B", position_name="司机")
    create_position(
        db,
        company=company,
        position_code="POS-C",
        position_name="兼职司机",
        is_active=False,
    )
    build_assembly(db, company=company, position=configured)

    def codes(**params: Any) -> list[str]:
        response = client.get(
            POSITION_CONFIGS_URL,
            headers=superuser_token_headers,
            params={"company_id": str(company.id), "limit": 500, **params},
        )
        assert response.status_code == 200, response.text
        return [item["position_code"] for item in response.json()["data"]]

    assert codes(configured=True) == ["POS-A"]
    assert codes(configured=False) == ["POS-B", "POS-C"]
    assert codes(position_is_active=False) == ["POS-C"]
    assert codes(keyword="pos-a") == ["POS-A"]
    assert codes(keyword="司机") == ["POS-B", "POS-C"]
    assert codes(keyword="会计", configured=False) == []

    page = client.get(
        POSITION_CONFIGS_URL,
        headers=superuser_token_headers,
        params={"company_id": str(company.id), "skip": 1, "limit": 1},
    ).json()
    assert page["count"] == 3
    assert [item["position_code"] for item in page["data"]] == ["POS-B"]


def test_list_rejects_unknown_company_and_invalid_page_bounds(
    client: TestClient, superuser_token_headers: dict[str, str]
) -> None:
    missing = client.get(
        POSITION_CONFIGS_URL,
        headers=superuser_token_headers,
        params={"company_id": str(uuid.uuid7())},
    )
    assert missing.status_code == 404
    assert error_detail(missing)["code"] == "not_found"

    for params in (
        {"company_id": str(uuid.uuid7()), "skip": -1},
        {"company_id": str(uuid.uuid7()), "limit": 501},
        {"company_id": str(uuid.uuid7()), "limit": 0},
    ):
        response = client.get(
            POSITION_CONFIGS_URL, headers=superuser_token_headers, params=params
        )
        assert response.status_code == 422, response.text


def test_get_returns_unconfigured_position_without_404(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    company = create_company(db)
    department = create_department(db, company=company)
    position = create_position(
        db, company=company, position_code="POS-DRIVER", position_name="司机"
    )
    create_employee(db, dept=department, position=position, employee_no="E-1")

    response = client.get(
        config_url(position.id), headers=superuser_token_headers
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["position_id"] == str(position.id)
    assert body["position_code"] == "POS-DRIVER"
    assert body["position_name"] == "司机"
    assert body["configured"] is False
    assert body["employee_count"] == 1
    assert body["composition"] is None
    assert body["calc_scheme"] is None
    assert body["workday_param"] is None
    assert body["note"] is None
    assert body["revision_no"] == 0
    assert body["created_at"] is None
    assert body["updated_at"] is None


def test_get_returns_the_configured_assembly(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    company = create_company(db)
    position = create_position(db, company=company)
    references = build_assembly(db, company=company, position=position)

    response = client.get(
        config_url(position.id), headers=superuser_token_headers
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["configured"] is True
    assert body["composition"]["id"] == str(references["comp_id"])
    assert body["calc_scheme"]["id"] == str(references["calc_scheme_id"])
    assert body["workday_param"]["id"] == str(references["workday_param_id"])
    assert body["created_at"] is not None
    assert body["updated_at"] is not None


def test_get_rejects_an_unknown_position(
    client: TestClient, superuser_token_headers: dict[str, str]
) -> None:
    response = client.get(
        config_url(uuid.uuid7()), headers=superuser_token_headers
    )

    assert response.status_code == 404
    assert error_detail(response)["code"] == "not_found"


def create_assembly_via_api(
    client: TestClient,
    headers: dict[str, str],
    position_id: uuid.UUID | str,
    *,
    comp_id: uuid.UUID,
    calc_scheme_id: uuid.UUID,
    workday_param_id: uuid.UUID,
    **overrides: Any,
) -> dict[str, Any]:
    response = client.put(
        config_url(position_id),
        headers=headers,
        json=upsert_payload(
            comp_id=comp_id,
            calc_scheme_id=calc_scheme_id,
            workday_param_id=workday_param_id,
            **overrides,
        ),
    )
    assert response.status_code == 200, response.text
    return response.json()


def test_upsert_creates_the_assembly_and_revision_one(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    company = create_company(db)
    position = create_position(db, company=company)
    composition = create_composition_identity(db, company=company)
    scheme = create_calc_scheme(db, company=company)
    workday = create_workday_param(db, company=company)

    response = client.put(
        config_url(position.id),
        headers=superuser_token_headers,
        json=upsert_payload(
            comp_id=composition.id,
            calc_scheme_id=scheme.id,
            workday_param_id=workday.id,
            note="首装配",
            change_note="初始化岗位薪资",
        ),
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["position_id"] == str(position.id)
    assert body["configured"] is True
    assert body["composition"]["id"] == str(composition.id)
    assert body["calc_scheme"]["id"] == str(scheme.id)
    assert body["workday_param"]["id"] == str(workday.id)
    assert body["note"] == "首装配"
    assert body["revision_no"] == 1

    assembly = db.exec(select(PositionPayrollConfig)).one()
    assert assembly.position_id == position.id
    assert assembly.comp_id == composition.id
    assert assembly.calc_scheme_id == scheme.id
    assert assembly.workday_param_id == workday.id
    assert assembly.note == "首装配"

    revision = db.exec(select(PayrollConfigRevision)).one()
    assert revision.entity_type == "position_payroll_config"
    assert revision.entity_id == position.id
    assert revision.version_no == 1
    assert revision.change_note == "初始化岗位薪资"
    assert revision.changed_by_name == settings.FIRST_SUPERUSER
    assert revision.snapshot == {
        "position_id": str(position.id),
        "company_id": str(company.id),
        "comp_id": str(composition.id),
        "calc_scheme_id": str(scheme.id),
        "workday_param_id": str(workday.id),
        "note": "首装配",
    }


def test_upsert_replaces_references_and_guards_the_revision(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    company = create_company(db)
    position = create_position(db, company=company)
    first_composition = create_composition_identity(db, company=company)
    first_scheme = create_calc_scheme(db, company=company)
    first_workday = create_workday_param(db, company=company)
    create_assembly_via_api(
        client,
        superuser_token_headers,
        position.id,
        comp_id=first_composition.id,
        calc_scheme_id=first_scheme.id,
        workday_param_id=first_workday.id,
    )
    second_composition = create_composition_identity(db, company=company)
    second_scheme = create_calc_scheme(db, company=company)
    second_workday = create_workday_param(db, company=company)

    response = client.put(
        config_url(position.id),
        headers=superuser_token_headers,
        json=upsert_payload(
            comp_id=second_composition.id,
            calc_scheme_id=second_scheme.id,
            workday_param_id=second_workday.id,
            note="年度重装配",
            base_revision_no=1,
            change_note="岗位调整",
        ),
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["revision_no"] == 2
    assert body["composition"]["id"] == str(second_composition.id)
    assert body["calc_scheme"]["id"] == str(second_scheme.id)
    assert body["workday_param"]["id"] == str(second_workday.id)
    assert body["note"] == "年度重装配"

    revisions = db.exec(
        select(PayrollConfigRevision).order_by(PayrollConfigRevision.version_no)
    ).all()
    assert [revision.version_no for revision in revisions] == [1, 2]
    assert revisions[1].change_note == "岗位调整"
    assert revisions[1].snapshot["comp_id"] == str(second_composition.id)
    assert revisions[1].snapshot["note"] == "年度重装配"
    assert revisions[0].snapshot["comp_id"] == str(first_composition.id)

    stale = client.put(
        config_url(position.id),
        headers=superuser_token_headers,
        json=upsert_payload(
            comp_id=second_composition.id,
            calc_scheme_id=second_scheme.id,
            workday_param_id=second_workday.id,
            base_revision_no=1,
        ),
    )
    assert stale.status_code == 409, stale.text
    detail = error_detail(stale)
    assert detail["code"] == "config_revision_conflict"
    assert detail["field_errors"] == {
        "base_revision_no": "配置已被他人修改，请刷新后重试"
    }

    no_change = client.put(
        config_url(position.id),
        headers=superuser_token_headers,
        json=upsert_payload(
            comp_id=second_composition.id,
            calc_scheme_id=second_scheme.id,
            workday_param_id=second_workday.id,
            note="年度重装配",
            base_revision_no=2,
        ),
    )
    assert no_change.status_code == 200, no_change.text
    assert no_change.json()["revision_no"] == 2
    assert len(db.exec(select(PayrollConfigRevision)).all()) == 2


def test_upsert_rejects_cross_company_inactive_and_unknown_references(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    company = create_company(db, company_code="C-ONE")
    other_company = create_company(db, company_code="C-TWO")
    position = create_position(db, company=company)
    local_comp = create_composition_identity(db, company=company)
    local_scheme = create_calc_scheme(db, company=company)
    local_workday = create_workday_param(db, company=company)

    other_comp = create_composition_identity(db, company=other_company)
    other_scheme = create_calc_scheme(db, company=other_company)
    other_workday = create_workday_param(db, company=other_company)
    inactive_comp = create_composition_identity(db, company=company, is_active=False)
    inactive_scheme = create_calc_scheme(db, company=company, is_active=False)
    inactive_workday = create_workday_param(db, company=company, is_active=False)

    def attempt(**overrides: Any) -> Any:
        payload = upsert_payload(
            comp_id=local_comp.id,
            calc_scheme_id=local_scheme.id,
            workday_param_id=local_workday.id,
        )
        payload.update(overrides)
        return client.put(
            config_url(position.id),
            headers=superuser_token_headers,
            json=payload,
        )

    cases = (
        (
            {"comp_id": str(other_comp.id)},
            "cross_company",
            "comp_id",
            "薪资构成必须属于同一公司",
        ),
        (
            {"calc_scheme_id": str(other_scheme.id)},
            "cross_company",
            "calc_scheme_id",
            "计算方案必须属于同一公司",
        ),
        (
            {"workday_param_id": str(other_workday.id)},
            "cross_company",
            "workday_param_id",
            "工作日参数必须属于同一公司",
        ),
        (
            {"comp_id": str(inactive_comp.id)},
            "inactive_reference",
            "comp_id",
            "薪资构成已停用",
        ),
        (
            {"calc_scheme_id": str(inactive_scheme.id)},
            "inactive_reference",
            "calc_scheme_id",
            "计算方案已停用",
        ),
        (
            {"workday_param_id": str(inactive_workday.id)},
            "inactive_reference",
            "workday_param_id",
            "工作日参数已停用",
        ),
        (
            {"comp_id": str(uuid.uuid7())},
            "invalid_reference",
            "comp_id",
            "薪资构成不存在",
        ),
        (
            {"calc_scheme_id": str(uuid.uuid7())},
            "invalid_reference",
            "calc_scheme_id",
            "计算方案不存在",
        ),
        (
            {"workday_param_id": str(uuid.uuid7())},
            "invalid_reference",
            "workday_param_id",
            "工作日参数不存在",
        ),
    )
    for overrides, code, field, message in cases:
        response = attempt(**overrides)
        assert response.status_code == 409, (overrides, response.text)
        detail = error_detail(response)
        assert detail["code"] == code, overrides
        assert detail["message"] == message, overrides
        assert detail["field_errors"] == {field: message}, overrides

    assert db.exec(select(PositionPayrollConfig)).all() == []
    assert db.exec(select(PayrollConfigRevision)).all() == []


def test_upsert_rejects_an_unknown_position(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    company = create_company(db)
    composition = create_composition_identity(db, company=company)
    scheme = create_calc_scheme(db, company=company)
    workday = create_workday_param(db, company=company)

    response = client.put(
        config_url(uuid.uuid7()),
        headers=superuser_token_headers,
        json=upsert_payload(
            comp_id=composition.id,
            calc_scheme_id=scheme.id,
            workday_param_id=workday.id,
        ),
    )

    assert response.status_code == 404
    assert error_detail(response)["code"] == "not_found"


def test_upsert_requires_every_reference_and_rejects_unknown_fields(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    company = create_company(db)
    position = create_position(db, company=company)
    composition = create_composition_identity(db, company=company)
    scheme = create_calc_scheme(db, company=company)
    workday = create_workday_param(db, company=company)
    payload = upsert_payload(
        comp_id=composition.id,
        calc_scheme_id=scheme.id,
        workday_param_id=workday.id,
    )

    for field in ("comp_id", "calc_scheme_id", "workday_param_id", "base_revision_no"):
        body = dict(payload)
        body.pop(field)
        response = client.put(
            config_url(position.id), headers=superuser_token_headers, json=body
        )
        assert response.status_code == 422, (field, response.text)

    for body in (
        {**payload, "position_id": str(position.id)},
        {**payload, "is_active": True},
        {**payload, "base_revision_no": -1},
    ):
        response = client.put(
            config_url(position.id), headers=superuser_token_headers, json=body
        )
        assert response.status_code == 422, response.text

    assert db.exec(select(PositionPayrollConfig)).all() == []


def test_concurrent_upserts_with_the_same_revision_conflict(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    company = create_company(db)
    position = create_position(db, company=company)
    first_composition = create_composition_identity(db, company=company)
    first_scheme = create_calc_scheme(db, company=company)
    first_workday = create_workday_param(db, company=company)
    create_assembly_via_api(
        client,
        superuser_token_headers,
        position.id,
        comp_id=first_composition.id,
        calc_scheme_id=first_scheme.id,
        workday_param_id=first_workday.id,
    )
    other_comps = (
        create_composition_identity(db, company=company),
        create_composition_identity(db, company=company),
    )
    start = Event()

    def reassemble(comp_id: uuid.UUID) -> tuple[str, str | int]:
        with Session(engine) as session:
            actor = session.exec(
                select(User).where(User.email == settings.FIRST_SUPERUSER)
            ).one()
            start.wait()
            try:
                updated = position_config_service.upsert_position_config(
                    session,
                    position.id,
                    PositionConfigUpsert(
                        comp_id=comp_id,
                        calc_scheme_id=first_scheme.id,
                        workday_param_id=first_workday.id,
                        base_revision_no=1,
                    ),
                    actor=actor,
                )
                return ("updated", updated.revision_no)
            except DomainError as error:
                session.rollback()
                return ("error", str(error.code))

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [
            pool.submit(reassemble, composition.id) for composition in other_comps
        ]
        start.set()
        results = [future.result() for future in futures]

    assert sorted(results) == [
        ("error", "config_revision_conflict"),
        ("updated", 2),
    ]
    fetched = client.get(
        config_url(position.id), headers=superuser_token_headers
    ).json()
    assert fetched["revision_no"] == 2
    assert len(db.exec(select(PayrollConfigRevision)).all()) == 2


def test_delete_removes_only_the_assembly_and_keeps_revisions(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    company = create_company(db)
    position = create_position(db, company=company)
    references = create_references(db, company=company)
    create_assembly_via_api(
        client,
        superuser_token_headers,
        position.id,
        comp_id=references["comp_id"],
        calc_scheme_id=references["calc_scheme_id"],
        workday_param_id=references["workday_param_id"],
    )

    response = client.delete(
        config_url(position.id), headers=superuser_token_headers
    )

    assert response.status_code == 200, response.text
    assert response.json() == {"message": "岗位薪资装配已删除"}

    assert db.exec(select(PositionPayrollConfig)).all() == []
    remaining = db.exec(select(PayrollConfigRevision)).all()
    assert len(remaining) == 1
    assert remaining[0].entity_id == position.id

    fetched = client.get(
        config_url(position.id), headers=superuser_token_headers
    ).json()
    assert fetched["configured"] is False
    assert fetched["revision_no"] == 1
    assert fetched["created_at"] is None

    revisions = client.get(
        revisions_url(position.id), headers=superuser_token_headers
    )
    assert revisions.status_code == 200, revisions.text
    assert revisions.json()["count"] == 1
    revision = revisions.json()["data"][0]
    detail = client.get(
        revision_url(position.id, revision["id"]),
        headers=superuser_token_headers,
    )
    assert detail.status_code == 200, detail.text
    assert detail.json()["snapshot"]["comp_id"] == str(references["comp_id"])

    assert (
        client.delete(
            config_url(position.id), headers=superuser_token_headers
        ).status_code
        == 404
    )
    assert (
        client.delete(
            config_url(uuid.uuid7()), headers=superuser_token_headers
        ).status_code
        == 404
    )


def test_recreate_after_delete_accepts_base_zero_and_continues_revisions(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    company = create_company(db)
    position = create_position(db, company=company)
    first = create_references(db, company=company)
    create_assembly_via_api(
        client,
        superuser_token_headers,
        position.id,
        comp_id=first["comp_id"],
        calc_scheme_id=first["calc_scheme_id"],
        workday_param_id=first["workday_param_id"],
    )
    assert (
        client.delete(
            config_url(position.id), headers=superuser_token_headers
        ).status_code
        == 200
    )

    second = create_references(db, company=company)
    recreated = client.put(
        config_url(position.id),
        headers=superuser_token_headers,
        json=upsert_payload(
            comp_id=second["comp_id"],
            calc_scheme_id=second["calc_scheme_id"],
            workday_param_id=second["workday_param_id"],
            base_revision_no=0,
        ),
    )

    assert recreated.status_code == 200, recreated.text
    assert recreated.json()["revision_no"] == 2
    assert recreated.json()["composition"]["id"] == str(second["comp_id"])

    stale = client.put(
        config_url(position.id),
        headers=superuser_token_headers,
        json=upsert_payload(
            comp_id=second["comp_id"],
            calc_scheme_id=second["calc_scheme_id"],
            workday_param_id=second["workday_param_id"],
            base_revision_no=0,
        ),
    )
    assert stale.status_code == 409, stale.text
    assert error_detail(stale)["code"] == "config_revision_conflict"

    updated = client.put(
        config_url(position.id),
        headers=superuser_token_headers,
        json=upsert_payload(
            comp_id=first["comp_id"],
            calc_scheme_id=second["calc_scheme_id"],
            workday_param_id=second["workday_param_id"],
            base_revision_no=2,
        ),
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["revision_no"] == 3


def test_revisions_are_listed_newest_first_and_scoped(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    company = create_company(db)
    position = create_position(db, company=company)
    first = create_references(db, company=company)
    second_composition = create_composition_identity(db, company=company)
    create_assembly_via_api(
        client,
        superuser_token_headers,
        position.id,
        comp_id=first["comp_id"],
        calc_scheme_id=first["calc_scheme_id"],
        workday_param_id=first["workday_param_id"],
        change_note="初始装配",
    )
    create_assembly_via_api(
        client,
        superuser_token_headers,
        position.id,
        comp_id=second_composition.id,
        calc_scheme_id=first["calc_scheme_id"],
        workday_param_id=first["workday_param_id"],
        base_revision_no=1,
        change_note="替换构成",
    )

    response = client.get(
        revisions_url(position.id),
        headers=superuser_token_headers,
        params={"skip": 0, "limit": 500},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["count"] == 2
    assert [item["version_no"] for item in body["data"]] == [2, 1]
    assert body["data"][0]["change_note"] == "替换构成"
    assert body["data"][0]["entity_type"] == "position_payroll_config"
    assert body["data"][0]["entity_id"] == str(position.id)
    assert body["data"][0]["snapshot"]["comp_id"] == str(second_composition.id)

    page = client.get(
        revisions_url(position.id),
        headers=superuser_token_headers,
        params={"skip": 1, "limit": 1},
    ).json()
    assert page["count"] == 2
    assert [item["version_no"] for item in page["data"]] == [1]

    revision_id = body["data"][0]["id"]
    detail = client.get(
        revision_url(position.id, revision_id), headers=superuser_token_headers
    )
    assert detail.status_code == 200, detail.text
    assert detail.json()["version_no"] == 2

    other_position = create_position(db, company=company)
    other_references = create_references(db, company=company)
    create_assembly_via_api(
        client,
        superuser_token_headers,
        other_position.id,
        comp_id=other_references["comp_id"],
        calc_scheme_id=other_references["calc_scheme_id"],
        workday_param_id=other_references["workday_param_id"],
    )

    wrong_scope = client.get(
        revision_url(other_position.id, revision_id),
        headers=superuser_token_headers,
    )
    assert wrong_scope.status_code == 404
    assert error_detail(wrong_scope)["code"] == "not_found"

    missing_revision = client.get(
        revision_url(position.id, uuid.uuid7()), headers=superuser_token_headers
    )
    assert missing_revision.status_code == 404

    unknown_position = client.get(
        revisions_url(uuid.uuid7()), headers=superuser_token_headers
    )
    assert unknown_position.status_code == 404


def _bind_employee_to_position(
    db: Session, *, company: Any, position: Position
) -> None:
    department = create_department(db, company=company)
    create_employee(
        db, dept=department, position=position, employee_no="E-STALE"
    )


def test_reference_changes_mark_only_eligible_current_months_stale(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    company = create_company(db)
    position = create_position(db, company=company)
    _bind_employee_to_position(db, company=company, position=position)
    first = create_references(db, company=company)
    second_composition = create_composition_identity(db, company=company)
    create_assembly_via_api(
        client,
        superuser_token_headers,
        position.id,
        comp_id=first["comp_id"],
        calc_scheme_id=first["calc_scheme_id"],
        workday_param_id=first["workday_param_id"],
    )

    current = current_payroll_month()
    calculated = create_payroll_month(
        db, company=company, month=current, status=PayrollMonthStatus.CALCULATED
    )
    confirmed = create_payroll_month(
        db,
        company=company,
        month=shift_month(current, 1),
        status=PayrollMonthStatus.CONFIRMED,
    )
    draft = create_payroll_month(
        db,
        company=company,
        month=shift_month(current, 2),
        status=PayrollMonthStatus.DRAFT,
    )
    historical = create_payroll_month(
        db,
        company=company,
        month=shift_month(current, -1),
        status=PayrollMonthStatus.CALCULATED,
    )
    paid = create_payroll_month(
        db,
        company=company,
        month=shift_month(current, 3),
        status=PayrollMonthStatus.PAID,
    )

    response = client.put(
        config_url(position.id),
        headers=superuser_token_headers,
        json=upsert_payload(
            comp_id=second_composition.id,
            calc_scheme_id=first["calc_scheme_id"],
            workday_param_id=first["workday_param_id"],
            base_revision_no=1,
        ),
    )
    assert response.status_code == 200, response.text

    for month in (calculated, confirmed):
        db.refresh(month)
        assert month.config_stale is True
        assert month.config_stale_detail is not None
        assert (
            month.config_stale_detail["entity_type"] == "position_payroll_config"
        )
        assert month.config_stale_detail["entity_id"] == str(position.id)

    for month in (draft, historical, paid):
        db.refresh(month)
        assert month.config_stale is False


def test_delete_marks_affected_months_stale(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    company = create_company(db)
    position = create_position(db, company=company)
    _bind_employee_to_position(db, company=company, position=position)
    references = create_references(db, company=company)
    create_assembly_via_api(
        client,
        superuser_token_headers,
        position.id,
        comp_id=references["comp_id"],
        calc_scheme_id=references["calc_scheme_id"],
        workday_param_id=references["workday_param_id"],
    )
    month = create_payroll_month(
        db,
        company=company,
        month=current_payroll_month(),
        status=PayrollMonthStatus.CALCULATED,
    )

    response = client.delete(
        config_url(position.id), headers=superuser_token_headers
    )
    assert response.status_code == 200, response.text

    db.refresh(month)
    assert month.config_stale is True


def test_note_only_changes_do_not_mark_months_stale(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    company = create_company(db)
    position = create_position(db, company=company)
    _bind_employee_to_position(db, company=company, position=position)
    references = create_references(db, company=company)
    create_assembly_via_api(
        client,
        superuser_token_headers,
        position.id,
        comp_id=references["comp_id"],
        calc_scheme_id=references["calc_scheme_id"],
        workday_param_id=references["workday_param_id"],
    )
    month = create_payroll_month(
        db,
        company=company,
        month=current_payroll_month(),
        status=PayrollMonthStatus.CALCULATED,
    )

    response = client.put(
        config_url(position.id),
        headers=superuser_token_headers,
        json=upsert_payload(
            comp_id=references["comp_id"],
            calc_scheme_id=references["calc_scheme_id"],
            workday_param_id=references["workday_param_id"],
            note="仅显示备注",
            base_revision_no=1,
        ),
    )
    assert response.status_code == 200, response.text
    assert response.json()["revision_no"] == 2

    db.refresh(month)
    assert month.config_stale is False
