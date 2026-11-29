"""Workday parameter HTTP contract.

The seam is ``/api/v1/payroll/workday-params`` (spec sections 4.6, 5.4, 5.8,
and 12.3.3). Tests assert the persisted contract and the Chinese error
envelope; concurrency cases use two real database sessions.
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
from app.enums import PayrollMonthStatus
from app.models import PayrollConfigRevision, User, WorkdayParam
from app.schemas_payroll.config import WorkdayParamUpdate
from app.services.payroll import workday_params as workday_service
from app.services.payroll.common import current_payroll_month
from app.services.payroll.errors import PAYROLL_ERROR_MESSAGES, PayrollErrorCode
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
)

WORKDAY_URL = f"{settings.API_V1_STR}/payroll/workday-params/"
OPERATOR_NAME = settings.FIRST_SUPERUSER


def workday_url(param_id: uuid.UUID | str) -> str:
    return f"{WORKDAY_URL}{param_id}"


def revisions_url(param_id: uuid.UUID | str) -> str:
    return f"{workday_url(param_id)}/revisions/"


def revision_url(param_id: uuid.UUID | str, revision_id: uuid.UUID | str) -> str:
    return f"{revisions_url(param_id)}{revision_id}"


def payload(company_id: uuid.UUID | str, **overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "company_id": str(company_id),
        "workday_code": "STD",
        "workday_name": "标准工作日参数",
        "work_hours": "8.00",
        "min_wage": "2000.00",
        "note": "初始参数",
        "is_active": True,
        **overrides,
    }
    return body


def create_workday(
    client: TestClient,
    headers: dict[str, str],
    company_id: uuid.UUID | str,
    **overrides: Any,
) -> dict[str, Any]:
    response = client.post(
        WORKDAY_URL, headers=headers, json=payload(company_id, **overrides)
    )
    assert response.status_code == 201, response.text
    return response.json()


def error_detail(response: Any) -> dict[str, Any]:
    return response.json()["detail"]


def shift_month(month: date, delta: int) -> date:
    index = month.year * 12 + month.month - 1 + delta
    return date(index // 12, index % 12 + 1, 1)


def test_workday_param_endpoints_require_login(client: TestClient) -> None:
    param_id = uuid.uuid7()
    for method, url, kwargs in (
        ("get", WORKDAY_URL, {"params": {"company_id": str(uuid.uuid7())}}),
        ("post", WORKDAY_URL, {"json": {}}),
        ("get", workday_url(param_id), {}),
        ("patch", workday_url(param_id), {"json": {}}),
        ("get", revisions_url(param_id), {}),
        ("get", revision_url(param_id, uuid.uuid7()), {}),
    ):
        response = getattr(client, method)(url, **kwargs)
        assert response.status_code == 401, (method, url, response.text)
        assert response.json() == {"detail": "未登录或登录状态已过期"}


def test_create_stores_values_defaults_and_appends_revision(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    company = create_company(db)

    created = create_workday(client, superuser_token_headers, company.id)

    assert created["company_id"] == str(company.id)
    assert created["workday_code"] == "STD"
    assert created["workday_name"] == "标准工作日参数"
    assert created["avg_pay_days"] == "21.75"
    assert created["work_hours"] == "8.00"
    assert created["ot_mult_weekday"] == "1.50"
    assert created["ot_mult_weekend"] == "2.00"
    assert created["ot_mult_holiday"] == "3.00"
    assert created["min_wage"] == "2000.00"
    assert created["min_wage_note"] is None
    assert created["is_active"] is True
    assert created["note"] == "初始参数"
    assert created["revision_no"] == 1
    assert created["position_count"] == 0
    assert created["positions"] == []

    row = db.exec(select(WorkdayParam)).one()
    assert row.company_id == company.id
    assert row.workday_code == "STD"
    assert str(row.avg_pay_days) == "21.75"

    revision = db.exec(select(PayrollConfigRevision)).one()
    assert revision.entity_type == "workday_param"
    assert revision.entity_id == row.id
    assert revision.version_no == 1
    assert revision.changed_by_name == OPERATOR_NAME
    assert revision.snapshot == {
        "company_id": str(company.id),
        "workday_code": "STD",
        "workday_name": "标准工作日参数",
        "avg_pay_days": "21.75",
        "work_hours": "8.00",
        "ot_mult_weekday": "1.50",
        "ot_mult_weekend": "2.00",
        "ot_mult_holiday": "3.00",
        "min_wage": "2000.00",
        "min_wage_note": None,
        "note": "初始参数",
        "is_active": True,
    }


def test_create_normalizes_the_code_and_is_company_unique(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    first_company = create_company(db, company_code="C-A")
    second_company = create_company(db, company_code="C-B")

    created = create_workday(
        client, superuser_token_headers, first_company.id, workday_code="  std-1  "
    )
    assert created["workday_code"] == "STD-1"

    duplicate = client.post(
        WORKDAY_URL,
        headers=superuser_token_headers,
        json=payload(first_company.id, workday_code="std-1"),
    )
    assert duplicate.status_code == 409, duplicate.text
    detail = error_detail(duplicate)
    assert detail["code"] == "duplicate_code"
    assert detail["field_errors"] == {"workday_code": "工作日参数编码已存在"}

    other_company = create_workday(
        client, superuser_token_headers, second_company.id, workday_code="std-1"
    )
    assert other_company["workday_code"] == "STD-1"


def test_create_validates_values_and_notes(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    company = create_company(db)

    invalid_cases: list[dict[str, Any]] = [
        {"avg_pay_days": "0"},
        {"avg_pay_days": "-1"},
        {"avg_pay_days": "1000"},
        {"work_hours": "0"},
        {"work_hours": "100"},
        {"ot_mult_weekday": "0.99"},
        {"ot_mult_weekend": "0"},
        {"ot_mult_holiday": "0.5"},
        {"min_wage": "-0.01"},
        {"min_wage": "1000000000000"},
        {"work_hours": "8.001"},
        {"note": "长" * 501},
        {"min_wage_note": "长" * 501},
        {"workday_code": "bad code!"},
        {"workday_name": ""},
    ]
    for overrides in invalid_cases:
        response = client.post(
            WORKDAY_URL,
            headers=superuser_token_headers,
            json=payload(company.id, **overrides),
        )
        assert response.status_code == 422, (overrides, response.text)

    required_removals = ("workday_code", "workday_name", "work_hours", "min_wage")
    for field in required_removals:
        body = payload(company.id)
        body.pop(field)
        response = client.post(WORKDAY_URL, headers=superuser_token_headers, json=body)
        assert response.status_code == 422, (field, response.text)

    assert db.exec(select(WorkdayParam)).all() == []


def test_list_supports_search_filter_sorting_and_pagination(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    company = create_company(db, company_code="C-LIST")
    other_company = create_company(db, company_code="C-OTHER")
    for code, name in (
        ("B-WORK", "生产工时"),
        ("A-WORK", "行政工时"),
        ("C-WORK", "研发工时"),
    ):
        create_workday(
            client,
            superuser_token_headers,
            company.id,
            workday_code=code,
            workday_name=name,
        )
    create_workday(
        client,
        superuser_token_headers,
        company.id,
        workday_code="OFF",
        workday_name="停用工时",
        is_active=False,
    )
    create_workday(client, superuser_token_headers, other_company.id)

    response = client.get(
        WORKDAY_URL,
        headers=superuser_token_headers,
        params={"company_id": str(company.id), "limit": 500},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["count"] == 4
    assert [item["workday_code"] for item in body["data"]] == [
        "A-WORK",
        "B-WORK",
        "C-WORK",
        "OFF",
    ]

    active = client.get(
        WORKDAY_URL,
        headers=superuser_token_headers,
        params={"company_id": str(company.id), "is_active": True},
    ).json()
    assert active["count"] == 3

    by_code = client.get(
        WORKDAY_URL,
        headers=superuser_token_headers,
        params={"company_id": str(company.id), "keyword": "b-work"},
    ).json()
    assert [item["workday_code"] for item in by_code["data"]] == ["B-WORK"]

    by_name = client.get(
        WORKDAY_URL,
        headers=superuser_token_headers,
        params={"company_id": str(company.id), "keyword": "研发"},
    ).json()
    assert [item["workday_code"] for item in by_name["data"]] == ["C-WORK"]

    page = client.get(
        WORKDAY_URL,
        headers=superuser_token_headers,
        params={"company_id": str(company.id), "skip": 1, "limit": 2},
    ).json()
    assert page["count"] == 4
    assert [item["workday_code"] for item in page["data"]] == ["B-WORK", "C-WORK"]

    other = client.get(
        WORKDAY_URL,
        headers=superuser_token_headers,
        params={"company_id": str(other_company.id)},
    ).json()
    assert [item["workday_code"] for item in other["data"]] == ["STD"]


def test_list_rejects_unknown_company_and_invalid_page_bounds(
    client: TestClient, superuser_token_headers: dict[str, str]
) -> None:
    missing = client.get(
        WORKDAY_URL,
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
            WORKDAY_URL, headers=superuser_token_headers, params=params
        )
        assert response.status_code == 422, response.text


def test_read_returns_usage_positions_and_revision(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    company = create_company(db)
    created = create_workday(client, superuser_token_headers, company.id)
    position = create_position(db, company=company)
    scheme = create_calc_scheme(db, company=company)
    create_position_assembly(
        db,
        position=position,
        comp_id=create_composition_id(db, company),
        calc_scheme_id=scheme.id,
        workday_param_id=uuid.UUID(created["id"]),
    )

    response = client.get(workday_url(created["id"]), headers=superuser_token_headers)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["revision_no"] == 1
    assert body["position_count"] == 1
    assert body["positions"] == [
        {
            "id": str(position.id),
            "position_code": position.position_code,
            "position_name": position.position_name,
            "is_active": position.is_active,
        }
    ]

    listed = client.get(
        WORKDAY_URL,
        headers=superuser_token_headers,
        params={"company_id": str(company.id)},
    ).json()
    assert listed["data"][0]["position_count"] == 1
    assert listed["data"][0]["positions"][0]["position_code"] == (
        position.position_code
    )


def test_read_rejects_an_unknown_workday_param(
    client: TestClient, superuser_token_headers: dict[str, str]
) -> None:
    response = client.get(workday_url(uuid.uuid7()), headers=superuser_token_headers)

    assert response.status_code == 404
    assert error_detail(response)["code"] == "not_found"


def test_update_appends_a_revision_and_guards_it_with_base_revision_no(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    company = create_company(db)
    created = create_workday(client, superuser_token_headers, company.id)

    response = client.patch(
        workday_url(created["id"]),
        headers=superuser_token_headers,
        json={
            "workday_name": "上海标准工时",
            "avg_pay_days": "22",
            "work_hours": "7.5",
            "ot_mult_weekday": "1.6",
            "ot_mult_weekend": "2.5",
            "ot_mult_holiday": "4",
            "min_wage": "2100",
            "min_wage_note": "上海 2026 年起执行",
            "note": "调整说明",
            "base_revision_no": 1,
            "change_note": "年度调薪口径",
        },
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["workday_name"] == "上海标准工时"
    assert body["avg_pay_days"] == "22.00"
    assert body["work_hours"] == "7.50"
    assert body["ot_mult_weekday"] == "1.60"
    assert body["ot_mult_weekend"] == "2.50"
    assert body["ot_mult_holiday"] == "4.00"
    assert body["min_wage"] == "2100.00"
    assert body["min_wage_note"] == "上海 2026 年起执行"
    assert body["note"] == "调整说明"
    assert body["revision_no"] == 2

    revisions = db.exec(
        select(PayrollConfigRevision).order_by(PayrollConfigRevision.version_no)
    ).all()
    assert [revision.version_no for revision in revisions] == [1, 2]
    assert revisions[1].change_note == "年度调薪口径"
    assert revisions[1].snapshot["avg_pay_days"] == "22.00"
    assert revisions[1].snapshot["work_hours"] == "7.50"
    assert revisions[1].snapshot["min_wage_note"] == "上海 2026 年起执行"
    assert revisions[1].snapshot["is_active"] is True

    stale = client.patch(
        workday_url(created["id"]),
        headers=superuser_token_headers,
        json={"note": "过期修订", "base_revision_no": 1},
    )
    assert stale.status_code == 409, stale.text
    detail = error_detail(stale)
    assert detail["code"] == "config_revision_conflict"
    assert detail["field_errors"] == {
        "base_revision_no": "配置已被他人修改，请刷新后重试"
    }

    no_change = client.patch(
        workday_url(created["id"]),
        headers=superuser_token_headers,
        json={"base_revision_no": 2},
    )
    assert no_change.status_code == 200, no_change.text
    assert no_change.json()["revision_no"] == 2


def test_update_rejects_immutable_and_null_fields(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    company = create_company(db)
    created = create_workday(client, superuser_token_headers, company.id)

    for field, value in (
        ("workday_code", "OTHER"),
        ("company_id", str(uuid.uuid7())),
    ):
        response = client.patch(
            workday_url(created["id"]),
            headers=superuser_token_headers,
            json={"base_revision_no": 1, field: value},
        )
        assert response.status_code == 422, (field, response.text)
        errors = response.json()["detail"]
        assert errors[0]["loc"][-1] == field
        assert errors[0]["msg"] == "该字段不可修改"

    for field in ("workday_name", "work_hours", "ot_mult_weekday", "min_wage"):
        response = client.patch(
            workday_url(created["id"]),
            headers=superuser_token_headers,
            json={"base_revision_no": 1, field: None},
        )
        assert response.status_code == 422, (field, response.text)

    fetched = client.get(
        workday_url(created["id"]), headers=superuser_token_headers
    ).json()
    assert fetched["revision_no"] == 1


def test_deactivation_is_blocked_while_a_position_references_the_parameter(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    company = create_company(db)
    created = create_workday(client, superuser_token_headers, company.id)
    position = create_position(db, company=company)
    scheme = create_calc_scheme(db, company=company)
    create_position_assembly(
        db,
        position=position,
        comp_id=create_composition_id(db, company),
        calc_scheme_id=scheme.id,
        workday_param_id=uuid.UUID(created["id"]),
    )

    response = client.patch(
        workday_url(created["id"]),
        headers=superuser_token_headers,
        json={"is_active": False, "base_revision_no": 1},
    )

    assert response.status_code == 409, response.text
    detail = error_detail(response)
    assert detail["code"] == "deactivate_blocked"
    assert detail["message"] == "无法停用：仍有 1 个岗位引用该工作日参数"
    assert detail["field_errors"] == {"is_active": "仍有岗位引用该工作日参数"}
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
        workday_url(created["id"]), headers=superuser_token_headers
    ).json()
    assert fetched["is_active"] is True
    assert fetched["revision_no"] == 1


def test_deactivation_succeeds_without_references(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    company = create_company(db)
    created = create_workday(client, superuser_token_headers, company.id)

    response = client.patch(
        workday_url(created["id"]),
        headers=superuser_token_headers,
        json={"is_active": False, "base_revision_no": 1},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["is_active"] is False
    assert body["revision_no"] == 2


def test_revisions_are_listed_newest_first_and_scoped_to_their_parameter(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    company = create_company(db)
    first = create_workday(client, superuser_token_headers, company.id)
    second = create_workday(
        client, superuser_token_headers, company.id, workday_code="OTHER"
    )
    client.patch(
        workday_url(first["id"]),
        headers=superuser_token_headers,
        json={"note": "第二次修订", "base_revision_no": 1, "change_note": "备注调整"},
    )

    response = client.get(revisions_url(first["id"]), headers=superuser_token_headers)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["count"] == 2
    assert [item["version_no"] for item in body["data"]] == [2, 1]
    assert body["data"][0]["change_note"] == "备注调整"
    assert body["data"][0]["snapshot"]["note"] == "第二次修订"
    assert body["data"][1]["snapshot"]["note"] == "初始参数"

    revision_id = body["data"][0]["id"]
    detail = client.get(
        revision_url(first["id"], revision_id), headers=superuser_token_headers
    )
    assert detail.status_code == 200, detail.text
    assert detail.json()["id"] == revision_id

    wrong_scope = client.get(
        revision_url(second["id"], revision_id), headers=superuser_token_headers
    )
    assert wrong_scope.status_code == 404
    assert error_detail(wrong_scope)["code"] == "not_found"


def test_there_is_no_hard_delete_endpoint(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    company = create_company(db)
    created = create_workday(client, superuser_token_headers, company.id)

    response = client.delete(
        workday_url(created["id"]), headers=superuser_token_headers
    )

    assert response.status_code == 405, response.text
    assert db.exec(select(WorkdayParam)).one() is not None


def test_payroll_responses_are_not_cacheable(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    company = create_company(db)
    created = create_workday(client, superuser_token_headers, company.id)

    response = client.get(workday_url(created["id"]), headers=superuser_token_headers)

    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"


def create_composition_id(db: Session, company: Any) -> uuid.UUID:
    """Create a minimal composition identity for a position assembly."""
    from app.models import CompensationComposition

    composition = CompensationComposition(
        company_id=company.id,
        comp_code=f"C{uuid.uuid4().hex[:6].upper()}",
        comp_name="测试构成",
    )
    db.add(composition)
    db.commit()
    db.refresh(composition)
    return composition.id


def test_concurrent_updates_with_the_same_revision_conflict(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    company = create_company(db)
    created = create_workday(client, superuser_token_headers, company.id)
    param_id = uuid.UUID(created["id"])
    start = Event()

    def rename(name: str) -> tuple[str, str | int]:
        with Session(engine) as session:
            actor = session.exec(
                select(User).where(User.email == settings.FIRST_SUPERUSER)
            ).one()
            start.wait()
            try:
                updated = workday_service.update_workday_param(
                    session,
                    param_id,
                    WorkdayParamUpdate(workday_name=name, base_revision_no=1),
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
    fetched = client.get(workday_url(param_id), headers=superuser_token_headers).json()
    assert fetched["revision_no"] == 2
    assert len(db.exec(select(PayrollConfigRevision)).all()) == 2


def test_invalid_workday_param_code_is_registered() -> None:
    assert PayrollErrorCode.INVALID_WORKDAY_PARAM == "invalid_workday_param"
    assert (
        PAYROLL_ERROR_MESSAGES[PayrollErrorCode.INVALID_WORKDAY_PARAM]
        == "工作日参数值不合法"
    )
    error = DomainError(PayrollErrorCode.INVALID_WORKDAY_PARAM, "参数不合法")
    assert error.status_code == 409


def bind_workday_to_employee(
    db: Session, *, company: Any, workday_param_id: uuid.UUID
) -> None:
    """Reference a workday set from one position and put an employee in it."""
    department = create_department(db, company=company)
    position = create_position(db, company=company, dept=department)
    scheme = create_calc_scheme(db, company=company)
    create_position_assembly(
        db,
        position=position,
        comp_id=create_composition_id(db, company),
        calc_scheme_id=scheme.id,
        workday_param_id=workday_param_id,
    )
    create_employee(db, dept=department, position=position)


def test_value_changes_mark_only_eligible_current_months_stale(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    company = create_company(db)
    created = create_workday(client, superuser_token_headers, company.id)
    param_id = uuid.UUID(created["id"])
    bind_workday_to_employee(db, company=company, workday_param_id=param_id)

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

    response = client.patch(
        workday_url(param_id),
        headers=superuser_token_headers,
        json={"avg_pay_days": "22", "base_revision_no": 1},
    )
    assert response.status_code == 200, response.text

    for month in (calculated, confirmed):
        db.refresh(month)
        assert month.config_stale is True
        assert month.config_stale_detail is not None
        assert month.config_stale_detail["entity_type"] == "workday_param"
        assert month.config_stale_detail["entity_id"] == str(param_id)

    for month in (draft, historical):
        db.refresh(month)
        assert month.config_stale is False


def test_display_only_changes_do_not_mark_months_stale(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    company = create_company(db)
    created = create_workday(client, superuser_token_headers, company.id)
    bind_workday_to_employee(
        db, company=company, workday_param_id=uuid.UUID(created["id"])
    )
    month = create_payroll_month(
        db,
        company=company,
        month=current_payroll_month(),
        status=PayrollMonthStatus.CALCULATED,
    )

    response = client.patch(
        workday_url(created["id"]),
        headers=superuser_token_headers,
        json={
            "workday_name": "仅显示变更",
            "note": "仅显示备注",
            "min_wage_note": "仅显示说明",
            "base_revision_no": 1,
        },
    )
    assert response.status_code == 200, response.text

    db.refresh(month)
    assert month.config_stale is False
