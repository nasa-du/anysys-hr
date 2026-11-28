"""Compensation composition identity, immutable versions, revisions, staleness.

The HTTP seam is ``/api/v1/payroll/compositions`` (spec sections 4.2-4.3, 5.2,
5.8, and 12.3.1). Tests assert the persisted contract and the Chinese error
envelope; concurrency cases use two real database sessions.
"""

import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime
from threading import Event
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func
from sqlmodel import Session, select

from app.core.config import settings
from app.core.db import engine
from app.core.errors import DomainError
from app.enums import PayrollMonthStatus
from app.models import (
    CompensationComposition,
    CompensationCompositionVersion,
    PayrollConfigRevision,
    User,
)
from app.schemas_payroll.config import (
    CompositionUpdate,
    CompositionVersionCreate,
)
from app.services.payroll import compositions as composition_service
from app.services.payroll.common import current_payroll_month
from tests.utils.factories import (
    create_company,
    create_department,
    create_employee,
    create_position,
)
from tests.utils.payroll_factories import (
    create_calc_scheme,
    create_payroll_month,
    create_position_assembly,
    create_workday_param,
)

COMPOSITIONS_URL = f"{settings.API_V1_STR}/payroll/compositions/"
OPERATOR_NAME = settings.FIRST_SUPERUSER

AMOUNTS: dict[str, str] = {
    "base_salary": "10000.00",
    "hightemp_subsidy": "300.00",
    "performance_salary": "2000.00",
    "overtime_pay": "1000.00",
    "confidentiality_allowance": "500.00",
    "social_subsidy": "200.00",
    "noncompete_subsidy": "0.00",
}
TOTAL = "14000.00"


def composition_url(comp_id: uuid.UUID | str) -> str:
    return f"{COMPOSITIONS_URL}{comp_id}"


def versions_url(comp_id: uuid.UUID | str) -> str:
    return f"{composition_url(comp_id)}/versions"


def versions_list_url(comp_id: uuid.UUID | str) -> str:
    return f"{versions_url(comp_id)}/"


def version_url(comp_id: uuid.UUID | str, version_id: uuid.UUID | str) -> str:
    return f"{versions_url(comp_id)}/{version_id}"


def revisions_url(comp_id: uuid.UUID | str) -> str:
    return f"{composition_url(comp_id)}/revisions/"


def revision_url(comp_id: uuid.UUID | str, revision_id: uuid.UUID | str) -> str:
    return f"{revisions_url(comp_id)}{revision_id}"


def payload(company_id: uuid.UUID | str, **overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "company_id": str(company_id),
        "comp_code": "STD",
        "comp_name": "标准薪资构成",
        "note": "初始版本",
        "is_active": True,
        **AMOUNTS,
    }
    body.update(overrides)
    return body


def create_composition(
    client: TestClient,
    headers: dict[str, str],
    company_id: uuid.UUID | str,
    **overrides: Any,
) -> dict[str, Any]:
    response = client.post(
        COMPOSITIONS_URL, headers=headers, json=payload(company_id, **overrides)
    )
    assert response.status_code == 201, response.text
    return response.json()


def error_detail(response: Any) -> dict[str, Any]:
    return response.json()["detail"]


def shift_month(month: date, delta: int) -> date:
    index = month.year * 12 + month.month - 1 + delta
    return date(index // 12, index % 12 + 1, 1)


def test_composition_endpoints_require_login(client: TestClient) -> None:
    comp_id = uuid.uuid7()
    for method, url, kwargs in (
        ("get", COMPOSITIONS_URL, {"params": {"company_id": str(uuid.uuid7())}}),
        ("post", COMPOSITIONS_URL, {"json": {}}),
        ("get", composition_url(comp_id), {}),
        ("patch", composition_url(comp_id), {"json": {}}),
        ("post", versions_url(comp_id), {"json": {}}),
        ("get", versions_list_url(comp_id), {}),
        ("get", version_url(comp_id, uuid.uuid7()), {}),
        ("get", revisions_url(comp_id), {}),
        ("get", revision_url(comp_id, uuid.uuid7()), {}),
    ):
        response = getattr(client, method)(url, **kwargs)
        assert response.status_code == 401, (method, url, response.text)
        assert response.json() == {"detail": "未登录或登录状态已过期"}


def test_create_atomically_creates_identity_version_one_and_revision(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    company = create_company(db)

    created = create_composition(client, superuser_token_headers, company.id)

    assert created["comp_code"] == "STD"
    assert created["comp_name"] == "标准薪资构成"
    assert created["company_id"] == str(company.id)
    assert created["is_active"] is True
    assert created["note"] == "初始版本"
    assert created["revision_no"] == 1
    assert created["version_count"] == 1
    assert created["position_count"] == 0
    assert created["positions"] == []
    current = created["current_version"]
    assert current["version_no"] == 1
    assert current["change_note"] is None
    assert current["created_by_name"] == OPERATOR_NAME
    assert {key: current[key] for key in AMOUNTS} == AMOUNTS
    assert current["total_package"] == TOTAL

    identity = db.exec(select(CompensationComposition)).one()
    versions = db.exec(select(CompensationCompositionVersion)).all()
    revisions = db.exec(select(PayrollConfigRevision)).all()
    assert identity.comp_code == "STD"
    assert len(versions) == 1
    assert versions[0].comp_id == identity.id
    assert versions[0].version_no == 1
    assert float(versions[0].total_package) == float(TOTAL)
    assert len(revisions) == 1
    assert revisions[0].entity_type == "compensation_composition"
    assert revisions[0].entity_id == identity.id
    assert revisions[0].version_no == 1
    assert revisions[0].snapshot["comp_code"] == "STD"
    assert revisions[0].snapshot["current_version_no"] == 1
    assert revisions[0].changed_by_name == OPERATOR_NAME


def test_create_normalizes_the_code_and_is_company_unique(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    first_company = create_company(db, company_code="C-A")
    second_company = create_company(db, company_code="C-B")

    created = create_composition(
        client, superuser_token_headers, first_company.id, comp_code="  std-1  "
    )
    assert created["comp_code"] == "STD-1"

    duplicate = client.post(
        COMPOSITIONS_URL,
        headers=superuser_token_headers,
        json=payload(first_company.id, comp_code="std-1"),
    )
    assert duplicate.status_code == 409, duplicate.text
    detail = error_detail(duplicate)
    assert detail["code"] == "duplicate_code"
    assert detail["field_errors"] == {"comp_code": "薪资构成编码已存在"}

    # The failed attempt leaves no orphan identity or version row.
    assert db.exec(select(func.count()).select_from(CompensationComposition)).one() == 1
    assert len(db.exec(select(CompensationCompositionVersion)).all()) == 1

    other = create_composition(
        client, superuser_token_headers, second_company.id, comp_code="STD-1"
    )
    assert other["comp_code"] == "STD-1"


def test_composition_code_and_company_are_immutable(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    company = create_company(db)
    created = create_composition(client, superuser_token_headers, company.id)

    for field, value in (
        ("comp_code", "OTHER"),
        ("company_id", str(uuid.uuid7())),
        (f"{'base'}_salary", "1.00"),
    ):
        response = client.patch(
            composition_url(created["id"]),
            headers=superuser_token_headers,
            json={"base_revision_no": 1, field: value},
        )
        assert response.status_code == 422, (field, response.text)
        errors = response.json()["detail"]
        assert errors[0]["loc"][-1] == field
        assert errors[0]["msg"] == "该字段不可修改"

    # The rejected patches never advanced the revision.
    fetched = client.get(
        composition_url(created["id"]), headers=superuser_token_headers
    ).json()
    assert fetched["revision_no"] == 1


def test_create_cross_checks_any_client_total(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    company = create_company(db)

    mismatch = client.post(
        COMPOSITIONS_URL,
        headers=superuser_token_headers,
        json=payload(company.id, total_package="13999.99"),
    )

    assert mismatch.status_code == 422, mismatch.text
    errors = mismatch.json()["detail"]
    assert errors[0]["loc"][-1] == "total_package"
    assert errors[0]["msg"] == "工资金额合计与七项明细之和不一致"
    assert db.exec(select(CompensationComposition)).all() == []

    matching = client.post(
        COMPOSITIONS_URL,
        headers=superuser_token_headers,
        json=payload(company.id, total_package=TOTAL),
    )
    assert matching.status_code == 201, matching.text
    assert matching.json()["current_version"]["total_package"] == TOTAL


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("base_salary", "-0.01"),
        ("performance_salary", "1.001"),
        ("total_package", "1000000000000.00"),
        ("noncompete_subsidy", "1000000000000.00"),
    ],
)
def test_create_validates_amounts(
    client: TestClient,
    superuser_token_headers: dict[str, str],
    db: Session,
    field: str,
    value: str,
) -> None:
    company = create_company(db)

    response = client.post(
        COMPOSITIONS_URL,
        headers=superuser_token_headers,
        json=payload(company.id, **{field: value}),
    )

    assert response.status_code == 422, response.text
    assert response.json()["detail"][0]["loc"][-1] == field


def test_create_requires_identity_and_amount_fields(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    company = create_company(db)
    body = payload(company.id)
    del body["comp_name"]
    del body["base_salary"]

    response = client.post(COMPOSITIONS_URL, headers=superuser_token_headers, json=body)

    assert response.status_code == 422, response.text
    missing = {
        error["loc"][-1]
        for error in response.json()["detail"]
        if error["msg"] == "此字段为必填项"
    }
    assert missing == {"comp_name", "base_salary"}


def test_list_supports_search_filter_sorting_and_pagination(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    company = create_company(db, company_code="C-LIST")
    other_company = create_company(db, company_code="C-OTHER")
    for code, name in (
        ("B", "生产岗位薪资构成"),
        ("A", "标准薪资构成"),
        ("C", "职能岗位薪资构成"),
    ):
        create_composition(
            client,
            superuser_token_headers,
            company.id,
            comp_code=code,
            comp_name=name,
        )
    create_composition(
        client,
        superuser_token_headers,
        company.id,
        comp_code="OFF",
        comp_name="停用构成",
        is_active=False,
    )
    create_composition(
        client, superuser_token_headers, other_company.id, comp_code="OTHER"
    )

    response = client.get(
        COMPOSITIONS_URL,
        headers=superuser_token_headers,
        params={"company_id": str(company.id), "limit": 500},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["count"] == 4
    assert [item["comp_code"] for item in body["data"]] == ["A", "B", "C", "OFF"]
    assert all(item["current_version"]["version_no"] == 1 for item in body["data"])
    assert body["data"][0]["current_version"]["total_package"] == TOTAL

    active = client.get(
        COMPOSITIONS_URL,
        headers=superuser_token_headers,
        params={"company_id": str(company.id), "is_active": True},
    ).json()
    assert active["count"] == 3

    by_code = client.get(
        COMPOSITIONS_URL,
        headers=superuser_token_headers,
        params={"company_id": str(company.id), "keyword": "b"},
    ).json()
    assert [item["comp_code"] for item in by_code["data"]] == ["B"]

    by_name = client.get(
        COMPOSITIONS_URL,
        headers=superuser_token_headers,
        params={"company_id": str(company.id), "keyword": "职能"},
    ).json()
    assert [item["comp_code"] for item in by_name["data"]] == ["C"]

    page = client.get(
        COMPOSITIONS_URL,
        headers=superuser_token_headers,
        params={"company_id": str(company.id), "skip": 1, "limit": 2},
    ).json()
    assert page["count"] == 4
    assert [item["comp_code"] for item in page["data"]] == ["B", "C"]

    other = client.get(
        COMPOSITIONS_URL,
        headers=superuser_token_headers,
        params={"company_id": str(other_company.id)},
    ).json()
    assert [item["comp_code"] for item in other["data"]] == ["OTHER"]


def test_list_rejects_unknown_company_and_invalid_page_bounds(
    client: TestClient, superuser_token_headers: dict[str, str]
) -> None:
    missing = client.get(
        COMPOSITIONS_URL,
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
            COMPOSITIONS_URL, headers=superuser_token_headers, params=params
        )
        assert response.status_code == 422, response.text


def test_read_returns_current_version_usage_positions_and_revision(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    company = create_company(db)
    created = create_composition(client, superuser_token_headers, company.id)
    position = create_position(db, company=company)
    scheme = create_calc_scheme(db, company=company)
    workday = create_workday_param(db, company=company)
    create_position_assembly(
        db,
        position=position,
        comp_id=uuid.UUID(created["id"]),
        calc_scheme_id=scheme.id,
        workday_param_id=workday.id,
    )

    response = client.get(
        composition_url(created["id"]), headers=superuser_token_headers
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["revision_no"] == 1
    assert body["version_count"] == 1
    assert body["position_count"] == 1
    assert body["positions"] == [
        {
            "id": str(position.id),
            "position_code": position.position_code,
            "position_name": position.position_name,
            "is_active": position.is_active,
        }
    ]
    assert body["current_version"]["version_no"] == 1

    listed = client.get(
        COMPOSITIONS_URL,
        headers=superuser_token_headers,
        params={"company_id": str(company.id)},
    ).json()
    assert listed["data"][0]["position_count"] == 1
    assert listed["data"][0]["positions"][0]["position_code"] == (
        position.position_code
    )


def test_read_rejects_an_unknown_composition(
    client: TestClient, superuser_token_headers: dict[str, str]
) -> None:
    response = client.get(
        composition_url(uuid.uuid7()), headers=superuser_token_headers
    )

    assert response.status_code == 404
    assert error_detail(response)["code"] == "not_found"


def test_version_creation_appends_an_immutable_version(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    company = create_company(db)
    created = create_composition(client, superuser_token_headers, company.id)

    response = client.post(
        versions_url(created["id"]),
        headers=superuser_token_headers,
        json={
            **AMOUNTS,
            "base_salary": "11000.00",
            "total_package": "15000.00",
            "change_note": "年度调薪",
            "base_version_no": 1,
        },
    )

    assert response.status_code == 201, response.text
    version = response.json()
    assert version["version_no"] == 2
    assert version["base_salary"] == "11000.00"
    assert version["total_package"] == "15000.00"
    assert version["change_note"] == "年度调薪"
    assert version["created_by_name"] == OPERATOR_NAME

    detail = client.get(
        composition_url(created["id"]), headers=superuser_token_headers
    ).json()
    assert detail["version_count"] == 2
    assert detail["current_version"]["version_no"] == 2
    assert detail["current_version"]["total_package"] == "15000.00"
    # Identity metadata was untouched, so no revision row was appended.
    assert detail["revision_no"] == 1

    versions = client.get(
        versions_list_url(created["id"]), headers=superuser_token_headers
    ).json()
    assert versions["count"] == 2
    assert [item["version_no"] for item in versions["data"]] == [2, 1]
    assert versions["data"][1]["base_salary"] == "10000.00"

    first = client.get(
        version_url(created["id"], versions["data"][1]["id"]),
        headers=superuser_token_headers,
    )
    assert first.status_code == 200, first.text
    assert first.json()["version_no"] == 1
    assert first.json()["base_salary"] == "10000.00"

    rows = db.exec(select(CompensationCompositionVersion)).all()
    assert len(rows) == 2
    assert {row.version_no for row in rows} == {1, 2}
    assert db.exec(select(func.count()).select_from(PayrollConfigRevision)).one() == 1


def test_version_conflict_returns_409(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    company = create_company(db)
    created = create_composition(client, superuser_token_headers, company.id)
    first = client.post(
        versions_url(created["id"]),
        headers=superuser_token_headers,
        json={**AMOUNTS, "base_version_no": 1},
    )
    assert first.status_code == 201, first.text

    stale = client.post(
        versions_url(created["id"]),
        headers=superuser_token_headers,
        json={**AMOUNTS, "base_version_no": 1},
    )

    assert stale.status_code == 409, stale.text
    detail = error_detail(stale)
    assert detail["code"] == "composition_version_conflict"
    assert "刷新" in detail["message"]
    assert detail["field_errors"] == {
        "base_version_no": "薪资构成已有新版本，请刷新后重试"
    }
    assert len(db.exec(select(CompensationCompositionVersion)).all()) == 2


def test_version_creation_cross_checks_the_client_total(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    company = create_company(db)
    created = create_composition(client, superuser_token_headers, company.id)

    response = client.post(
        versions_url(created["id"]),
        headers=superuser_token_headers,
        json={**AMOUNTS, "total_package": "1.00", "base_version_no": 1},
    )

    assert response.status_code == 422, response.text
    errors = response.json()["detail"]
    assert errors[0]["loc"][-1] == "total_package"
    assert errors[0]["msg"] == "工资金额合计与七项明细之和不一致"
    assert len(db.exec(select(CompensationCompositionVersion)).all()) == 1


def test_version_detail_must_belong_to_its_composition(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    company = create_company(db)
    first = create_composition(client, superuser_token_headers, company.id)
    second = create_composition(
        client, superuser_token_headers, company.id, comp_code="OTHER"
    )
    version = client.get(
        versions_list_url(first["id"]), headers=superuser_token_headers
    ).json()["data"][0]

    response = client.get(
        version_url(second["id"], version["id"]), headers=superuser_token_headers
    )

    assert response.status_code == 404
    assert error_detail(response)["code"] == "not_found"


def test_metadata_update_appends_a_revision(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    company = create_company(db)
    created = create_composition(client, superuser_token_headers, company.id)

    response = client.patch(
        composition_url(created["id"]),
        headers=superuser_token_headers,
        json={
            "comp_name": "标准薪资构成（新）",
            "note": "名称调整",
            "base_revision_no": 1,
            "change_note": "修订说明",
        },
    )

    assert response.status_code == 200, response.text
    updated = response.json()
    assert updated["comp_name"] == "标准薪资构成（新）"
    assert updated["note"] == "名称调整"
    assert updated["revision_no"] == 2
    assert updated["version_count"] == 1
    assert updated["current_version"]["version_no"] == 1

    revisions = client.get(
        revisions_url(created["id"]), headers=superuser_token_headers
    ).json()
    assert revisions["count"] == 2
    assert [item["version_no"] for item in revisions["data"]] == [2, 1]
    latest = revisions["data"][0]
    assert latest["snapshot"]["comp_name"] == "标准薪资构成（新）"
    assert latest["snapshot"]["note"] == "名称调整"
    assert latest["change_note"] == "修订说明"
    assert latest["changed_by_name"] == OPERATOR_NAME

    one = client.get(
        revision_url(created["id"], latest["id"]),
        headers=superuser_token_headers,
    )
    assert one.status_code == 200, one.text
    assert one.json()["version_no"] == 2
    assert one.json()["snapshot"]["current_version_no"] == 1


def test_metadata_conflict_returns_409(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    company = create_company(db)
    created = create_composition(client, superuser_token_headers, company.id)
    first = client.patch(
        composition_url(created["id"]),
        headers=superuser_token_headers,
        json={"comp_name": "第一次修改", "base_revision_no": 1},
    )
    assert first.status_code == 200, first.text

    stale = client.patch(
        composition_url(created["id"]),
        headers=superuser_token_headers,
        json={"comp_name": "第二次修改", "base_revision_no": 1},
    )

    assert stale.status_code == 409, stale.text
    detail = error_detail(stale)
    assert detail["code"] == "config_revision_conflict"
    assert detail["field_errors"] == {
        "base_revision_no": "配置已被他人修改，请刷新后重试"
    }
    assert len(db.exec(select(PayrollConfigRevision)).all()) == 2
    fetched = client.get(
        composition_url(created["id"]), headers=superuser_token_headers
    ).json()
    assert fetched["comp_name"] == "第一次修改"


def test_metadata_update_without_changes_does_not_append_a_revision(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    company = create_company(db)
    created = create_composition(client, superuser_token_headers, company.id)

    response = client.patch(
        composition_url(created["id"]),
        headers=superuser_token_headers,
        json={"base_revision_no": 1},
    )

    assert response.status_code == 200, response.text
    assert response.json()["revision_no"] == 1
    assert len(db.exec(select(PayrollConfigRevision)).all()) == 1


def test_metadata_update_rejects_explicit_nulls(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    company = create_company(db)
    created = create_composition(client, superuser_token_headers, company.id)

    for field in ("comp_name", "is_active"):
        response = client.patch(
            composition_url(created["id"]),
            headers=superuser_token_headers,
            json={"base_revision_no": 1, field: None},
        )
        assert response.status_code == 422, (field, response.text)
        assert response.json()["detail"][0]["msg"] == "该字段不能为空"


def test_deactivation_is_blocked_while_referenced(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    company = create_company(db)
    created = create_composition(client, superuser_token_headers, company.id)
    position = create_position(db, company=company)
    scheme = create_calc_scheme(db, company=company)
    workday = create_workday_param(db, company=company)
    create_position_assembly(
        db,
        position=position,
        comp_id=uuid.UUID(created["id"]),
        calc_scheme_id=scheme.id,
        workday_param_id=workday.id,
    )

    response = client.patch(
        composition_url(created["id"]),
        headers=superuser_token_headers,
        json={"is_active": False, "base_revision_no": 1},
    )

    assert response.status_code == 409, response.text
    detail = error_detail(response)
    assert detail["code"] == "deactivate_blocked"
    assert detail["blocker_count"] == 1
    assert detail["blockers"] == [
        {
            "type": "position",
            "id": str(position.id),
            "code": position.position_code,
            "label": f"{position.position_code} {position.position_name}",
        }
    ]
    fetched = client.get(
        composition_url(created["id"]), headers=superuser_token_headers
    ).json()
    assert fetched["is_active"] is True
    assert fetched["revision_no"] == 1


def test_deactivation_succeeds_without_references(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    company = create_company(db)
    created = create_composition(client, superuser_token_headers, company.id)

    response = client.patch(
        composition_url(created["id"]),
        headers=superuser_token_headers,
        json={"is_active": False, "base_revision_no": 1},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["is_active"] is False
    assert body["revision_no"] == 2


def test_there_is_no_hard_delete_endpoint(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    company = create_company(db)
    created = create_composition(client, superuser_token_headers, company.id)

    response = client.delete(
        composition_url(created["id"]), headers=superuser_token_headers
    )

    assert response.status_code == 405, response.text
    assert db.exec(select(CompensationComposition)).one() is not None


def test_revision_detail_must_belong_to_its_composition(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    company = create_company(db)
    first = create_composition(client, superuser_token_headers, company.id)
    second = create_composition(
        client, superuser_token_headers, company.id, comp_code="OTHER"
    )
    revision = client.get(
        revisions_url(first["id"]), headers=superuser_token_headers
    ).json()["data"][0]

    response = client.get(
        revision_url(second["id"], revision["id"]),
        headers=superuser_token_headers,
    )

    assert response.status_code == 404
    assert error_detail(response)["code"] == "not_found"


def bind_composition_to_employee(
    db: Session, *, company, comp_id: uuid.UUID | str
) -> None:
    """Reference a composition from one position and put an employee in it."""
    department = create_department(db, company=company)
    position = create_position(db, company=company, dept=department)
    scheme = create_calc_scheme(db, company=company)
    workday = create_workday_param(db, company=company)
    create_position_assembly(
        db,
        position=position,
        comp_id=uuid.UUID(str(comp_id)),
        calc_scheme_id=scheme.id,
        workday_param_id=workday.id,
    )
    create_employee(db, dept=department, position=position)


def test_value_changes_mark_only_eligible_current_months_stale(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    company = create_company(db)
    other_company = create_company(db)
    created = create_composition(client, superuser_token_headers, company.id)
    bind_composition_to_employee(db, company=company, comp_id=created["id"])
    unreferenced = create_composition(
        client, superuser_token_headers, company.id, comp_code="OTHER"
    )
    current = current_payroll_month()
    historical = shift_month(current, -1)
    future = shift_month(current, 1)

    calculated = create_payroll_month(
        db, company=company, month=current, status=PayrollMonthStatus.CALCULATED
    )
    confirmed = create_payroll_month(
        db, company=company, month=future, status=PayrollMonthStatus.CONFIRMED
    )
    draft = create_payroll_month(
        db,
        company=company,
        month=shift_month(current, 2),
        status=PayrollMonthStatus.DRAFT,
    )
    paid = create_payroll_month(
        db,
        company=company,
        month=shift_month(current, 3),
        status=PayrollMonthStatus.PAID,
    )
    old = create_payroll_month(
        db,
        company=company,
        month=historical,
        status=PayrollMonthStatus.CALCULATED,
    )
    foreign = create_payroll_month(
        db,
        company=other_company,
        month=current,
        status=PayrollMonthStatus.CALCULATED,
    )

    # A version of a composition no position references affects no month.
    unrelated = client.post(
        versions_url(unreferenced["id"]),
        headers=superuser_token_headers,
        json={**AMOUNTS, "base_salary": "11000.00", "base_version_no": 1},
    )
    assert unrelated.status_code == 201, unrelated.text
    for row in (calculated, confirmed):
        db.refresh(row)
        assert row.config_stale is False

    response = client.post(
        versions_url(created["id"]),
        headers=superuser_token_headers,
        json={**AMOUNTS, "base_salary": "11000.00", "base_version_no": 1},
    )
    assert response.status_code == 201, response.text

    for row in (calculated, confirmed):
        db.refresh(row)
        assert row.config_stale is True
        assert row.config_stale_detail is not None
        detail = row.config_stale_detail
        assert detail["entity_type"] == "compensation_composition"
        assert detail["entity_id"] == created["id"]
        marked_at = datetime.fromisoformat(detail["marked_at"])
        assert marked_at.tzinfo is not None

    for row in (draft, paid, old, foreign):
        db.refresh(row)
        assert row.config_stale is False
        assert row.config_stale_detail is None


def test_display_only_metadata_does_not_mark_months_stale(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    company = create_company(db)
    created = create_composition(client, superuser_token_headers, company.id)
    bind_composition_to_employee(db, company=company, comp_id=created["id"])
    month = create_payroll_month(
        db,
        company=company,
        month=current_payroll_month(),
        status=PayrollMonthStatus.CALCULATED,
    )

    response = client.patch(
        composition_url(created["id"]),
        headers=superuser_token_headers,
        json={
            "comp_name": "标准薪资构成（新）",
            "note": "仅展示信息",
            "base_revision_no": 1,
        },
    )

    assert response.status_code == 200, response.text
    db.refresh(month)
    assert month.config_stale is False
    assert month.config_stale_detail is None


def test_unreferenced_active_state_toggle_marks_nothing_stale(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    company = create_company(db)
    created = create_composition(client, superuser_token_headers, company.id)
    month = create_payroll_month(
        db,
        company=company,
        month=current_payroll_month(),
        status=PayrollMonthStatus.CONFIRMED,
    )

    # Deactivation is only allowed without references, so no month can have
    # used the composition; the reverse-dependency closure is empty.
    response = client.patch(
        composition_url(created["id"]),
        headers=superuser_token_headers,
        json={"is_active": False, "base_revision_no": 1},
    )

    assert response.status_code == 200, response.text
    assert response.json()["is_active"] is False
    db.refresh(month)
    assert month.config_stale is False
    assert month.config_stale_detail is None


def test_an_unchanged_amount_version_does_not_mark_months_stale(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    company = create_company(db)
    created = create_composition(client, superuser_token_headers, company.id)
    bind_composition_to_employee(db, company=company, comp_id=created["id"])
    month = create_payroll_month(
        db,
        company=company,
        month=current_payroll_month(),
        status=PayrollMonthStatus.CALCULATED,
    )

    response = client.post(
        versions_url(created["id"]),
        headers=superuser_token_headers,
        json={
            **AMOUNTS,
            "base_version_no": 1,
            "change_note": "仅补充说明，金额未变",
        },
    )

    assert response.status_code == 201, response.text
    db.refresh(month)
    assert month.config_stale is False
    assert month.config_stale_detail is None


def test_payroll_responses_are_not_cacheable(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    company = create_company(db)
    created = create_composition(client, superuser_token_headers, company.id)

    responses = (
        client.get(
            COMPOSITIONS_URL,
            headers=superuser_token_headers,
            params={"company_id": str(company.id)},
        ),
        client.get(composition_url(created["id"]), headers=superuser_token_headers),
    )

    for response in responses:
        assert response.status_code == 200, response.text
        assert response.headers["cache-control"] == "no-store"


def test_concurrent_metadata_updates_with_the_same_revision_conflict(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    company = create_company(db)
    created = create_composition(client, superuser_token_headers, company.id)
    comp_id = uuid.UUID(created["id"])
    start = Event()

    def rename(name: str) -> tuple[str, str | int]:
        with Session(engine) as session:
            actor = session.exec(
                select(User).where(User.email == settings.FIRST_SUPERUSER)
            ).one()
            start.wait()
            try:
                updated = composition_service.update_composition(
                    session,
                    comp_id,
                    CompositionUpdate(comp_name=name, base_revision_no=1),
                    actor=actor,
                )
                return ("updated", updated.revision_no)
            except DomainError as error:
                session.rollback()
                return ("error", str(error.code))

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(rename, name) for name in ("并发甲", "并发乙")]
        start.set()
        results = [future.result() for future in futures]

    assert sorted(results) == [
        ("error", "config_revision_conflict"),
        ("updated", 2),
    ]
    fetched = client.get(
        composition_url(comp_id), headers=superuser_token_headers
    ).json()
    assert fetched["revision_no"] == 2
    assert len(db.exec(select(PayrollConfigRevision)).all()) == 2


def test_concurrent_versions_with_the_same_base_version_conflict(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    company = create_company(db)
    created = create_composition(client, superuser_token_headers, company.id)
    comp_id = uuid.UUID(created["id"])
    start = Event()

    def add_version(base_salary: str) -> tuple[str, str | int]:
        with Session(engine) as session:
            actor = session.exec(
                select(User).where(User.email == settings.FIRST_SUPERUSER)
            ).one()
            payload_model = CompositionVersionCreate(
                **{**AMOUNTS, "base_salary": base_salary},
                base_version_no=1,
                change_note="并发版本",
            )
            start.wait()
            try:
                version = composition_service.create_version(
                    session, comp_id, payload_model, actor=actor
                )
                return ("created", version.version_no)
            except DomainError as error:
                session.rollback()
                return ("error", str(error.code))

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [
            pool.submit(add_version, value) for value in ("11000.00", "12000.00")
        ]
        start.set()
        results = [future.result() for future in futures]

    assert sorted(results) == [
        ("created", 2),
        ("error", "composition_version_conflict"),
    ]
    rows = db.exec(select(CompensationCompositionVersion)).all()
    assert len(rows) == 2
    assert {row.version_no for row in rows} == {1, 2}


def test_current_payroll_month_is_the_shanghai_calendar_month() -> None:
    shanghai_today = datetime.now(ZoneInfo("Asia/Shanghai")).date()
    current = current_payroll_month()

    assert current == shanghai_today.replace(day=1)
