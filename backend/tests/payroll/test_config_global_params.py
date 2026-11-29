"""System-wide statutory parameter HTTP contract.

The seam is ``/api/v1/payroll/global-params`` (spec sections 4.8, 5.6, 5.9,
and 12.3.6). Global parameters have no company scope; the six seeded keys are
insert-only defaults and every edit appends a configuration revision.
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
from app.models import PayrollConfigRevision, PayrollGlobalParam, User
from app.schemas_payroll.config import GlobalParamUpdate
from app.services.payroll import global_params as global_service
from app.services.payroll.common import current_payroll_month
from tests.utils.factories import create_company
from tests.utils.payroll_factories import create_payroll_month

GLOBALS_URL = f"{settings.API_V1_STR}/payroll/global-params/"
FORMULAS = f"{settings.API_V1_STR}/payroll/formulas"
OPERATOR_NAME = settings.FIRST_SUPERUSER

SEEDED_KEYS = [
    "tax_threshold",
    "tax_rate",
    "social_rate",
    "confidentiality_tier",
    "hightemp_tier",
    "tax_brackets",
]


def global_url(param_id: uuid.UUID | str) -> str:
    return f"{GLOBALS_URL}{param_id}"


def revisions_url(param_id: uuid.UUID | str) -> str:
    return f"{global_url(param_id)}/revisions/"


def revision_url(param_id: uuid.UUID | str, revision_id: uuid.UUID | str) -> str:
    return f"{revisions_url(param_id)}{revision_id}"


def payload(**overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "key": "meal_standard",
        "label": "餐补标准",
        "category": "subsidy",
        "value_type": "number",
        "numeric_value": "300.50",
        "note": "自定义口径",
        "is_active": True,
        **overrides,
    }
    return body


def create_global(
    client: TestClient,
    headers: dict[str, str],
    **overrides: Any,
) -> dict[str, Any]:
    response = client.post(GLOBALS_URL, headers=headers, json=payload(**overrides))
    assert response.status_code == 201, response.text
    return response.json()


def error_detail(response: Any) -> dict[str, Any]:
    return response.json()["detail"]


def shift_month(month: date, delta: int) -> date:
    index = month.year * 12 + month.month - 1 + delta
    return date(index // 12, index % 12 + 1, 1)


def seeded(db: Session, key: str) -> PayrollGlobalParam:
    return db.exec(
        select(PayrollGlobalParam).where(PayrollGlobalParam.key == key)
    ).one()


def test_global_param_endpoints_require_login(client: TestClient) -> None:
    param_id = uuid.uuid7()
    for method, url, kwargs in (
        ("get", GLOBALS_URL, {}),
        ("post", GLOBALS_URL, {"json": {}}),
        ("get", global_url(param_id), {}),
        ("patch", global_url(param_id), {"json": {}}),
        ("get", revisions_url(param_id), {}),
        ("get", revision_url(param_id, uuid.uuid7()), {}),
    ):
        response = getattr(client, method)(url, **kwargs)
        assert response.status_code == 401, (method, url, response.text)
        assert response.json() == {"detail": "未登录或登录状态已过期"}


def test_list_returns_the_six_seeded_keys_in_display_order(
    client: TestClient, superuser_token_headers: dict[str, str]
) -> None:
    response = client.get(GLOBALS_URL, headers=superuser_token_headers)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["count"] == 6
    assert [item["key"] for item in body["data"]] == SEEDED_KEYS
    assert [item["revision_no"] for item in body["data"]] == [0] * 6

    threshold = body["data"][0]
    assert threshold["id"]
    assert threshold["label"] == "个税起征点"
    assert threshold["category"] == "tax"
    assert threshold["value_type"] == "number"
    assert threshold["numeric_value"] == "5000"
    assert threshold["json_value"] is None
    assert threshold["display_order"] == 10
    assert threshold["is_active"] is True

    tiers = body["data"][3]
    assert tiers["key"] == "confidentiality_tier"
    assert tiers["value_type"] == "json"
    assert tiers["numeric_value"] is None
    assert tiers["json_value"][0] == {"level": 5, "label": "高层", "amount": 5000}

    assert body["data"][1]["numeric_value"] == "0.03"
    assert body["data"][2]["numeric_value"] == "0.23338"


def test_list_supports_filters_search_and_pagination(
    client: TestClient, superuser_token_headers: dict[str, str]
) -> None:
    tax = client.get(
        GLOBALS_URL,
        headers=superuser_token_headers,
        params={"category": "tax"},
    ).json()
    assert [item["key"] for item in tax["data"]] == [
        "tax_threshold",
        "tax_rate",
        "tax_brackets",
    ]

    json_params = client.get(
        GLOBALS_URL,
        headers=superuser_token_headers,
        params={"value_type": "json"},
    ).json()
    assert [item["key"] for item in json_params["data"]] == [
        "confidentiality_tier",
        "hightemp_tier",
        "tax_brackets",
    ]

    by_key = client.get(
        GLOBALS_URL,
        headers=superuser_token_headers,
        params={"keyword": "hightemp"},
    ).json()
    assert [item["key"] for item in by_key["data"]] == ["hightemp_tier"]

    by_label = client.get(
        GLOBALS_URL,
        headers=superuser_token_headers,
        params={"keyword": "社保"},
    ).json()
    assert [item["key"] for item in by_label["data"]] == ["social_rate"]

    inactive = client.get(
        GLOBALS_URL,
        headers=superuser_token_headers,
        params={"is_active": False},
    ).json()
    assert inactive == {"data": [], "count": 0}

    page = client.get(
        GLOBALS_URL,
        headers=superuser_token_headers,
        params={"skip": 1, "limit": 2},
    ).json()
    assert page["count"] == 6
    assert [item["key"] for item in page["data"]] == ["tax_rate", "social_rate"]

    for params in ({"skip": -1}, {"limit": 501}, {"limit": 0}):
        response = client.get(
            GLOBALS_URL, headers=superuser_token_headers, params=params
        )
        assert response.status_code == 422, response.text


def test_create_numeric_parameter_appends_revision_one(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    created = create_global(client, superuser_token_headers)

    assert created["key"] == "meal_standard"
    assert created["label"] == "餐补标准"
    assert created["category"] == "subsidy"
    assert created["value_type"] == "number"
    assert created["numeric_value"] == "300.5"
    assert created["json_value"] is None
    assert created["display_order"] == 70
    assert created["is_active"] is True
    assert created["note"] == "自定义口径"
    assert created["revision_no"] == 1

    row = db.exec(
        select(PayrollGlobalParam).where(PayrollGlobalParam.key == "meal_standard")
    ).one()
    assert str(row.numeric_value) == "300.500000"
    assert row.json_value is None

    revision = db.exec(select(PayrollConfigRevision)).one()
    assert revision.entity_type == "payroll_global_param"
    assert revision.entity_id == row.id
    assert revision.version_no == 1
    assert revision.changed_by_name == OPERATOR_NAME
    assert revision.snapshot == {
        "key": "meal_standard",
        "label": "餐补标准",
        "category": "subsidy",
        "value_type": "number",
        "numeric_value": "300.5",
        "json_value": None,
        "display_order": 70,
        "is_active": True,
        "note": "自定义口径",
    }


def test_create_json_parameter_preserves_the_value(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    tiers = [{"key": "a", "label": "甲档", "amount": 10}]
    created = create_global(
        client,
        superuser_token_headers,
        key="meal_tier",
        label="餐补档",
        value_type="json",
        numeric_value=None,
        json_value=tiers,
        display_order=5,
    )

    assert created["value_type"] == "json"
    assert created["numeric_value"] is None
    assert created["json_value"] == tiers
    assert created["display_order"] == 5

    row = seeded(db, "meal_tier")
    assert row.json_value == tiers
    assert row.numeric_value is None


def test_create_enforces_number_json_exclusivity(
    client: TestClient, superuser_token_headers: dict[str, str]
) -> None:
    invalid_cases: list[dict[str, Any]] = [
        {"numeric_value": None},
        {"numeric_value": None, "json_value": [{"amount": 1}]},
        {"numeric_value": "1", "json_value": [{"amount": 1}]},
        {"value_type": "json", "numeric_value": "1", "json_value": None},
        {"value_type": "json", "numeric_value": "1"},
        {"value_type": "json", "numeric_value": None, "json_value": None},
        {"value_type": "text"},
        {"key": "MealStandard"},
        {"key": "1meal"},
        {"key": "meal-standard"},
        {"key": ""},
        {"key": "a" * 65},
        {"label": ""},
        {"category": ""},
        {"note": "长" * 501},
        {"numeric_value": "0.0000001"},
        {"numeric_value": "1000000000000"},
        {"numeric_value": "-1000000000000"},
        {"display_order": "first"},
    ]
    for overrides in invalid_cases:
        response = client.post(
            GLOBALS_URL, headers=superuser_token_headers, json=payload(**overrides)
        )
        assert response.status_code == 422, (overrides, response.text)

    assert db_empty(client, superuser_token_headers)


def db_empty(client: TestClient, headers: dict[str, str]) -> bool:
    body = client.get(GLOBALS_URL, headers=headers).json()
    return body["count"] == 6


def test_create_rejects_duplicate_and_reserved_keys(
    client: TestClient, superuser_token_headers: dict[str, str]
) -> None:
    duplicate = client.post(
        GLOBALS_URL,
        headers=superuser_token_headers,
        json=payload(key="tax_threshold", numeric_value="6000"),
    )
    assert duplicate.status_code == 409, duplicate.text
    detail = error_detail(duplicate)
    assert detail["code"] == "duplicate_code"
    assert detail["field_errors"] == {"key": "全局参数键已存在"}

    for key in ("sum", "min_wage", "base_salary", "net"):
        response = client.post(
            GLOBALS_URL,
            headers=superuser_token_headers,
            json=payload(key=key),
        )
        assert response.status_code == 409, (key, response.text)
        detail = error_detail(response)
        assert detail["code"] == "invalid_global_param"
        assert detail["field_errors"] == {"key": "参数键与现有字段或保留字冲突"}


def test_read_returns_a_seeded_parameter_and_rejects_unknown_ids(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    row = seeded(db, "tax_rate")

    response = client.get(global_url(row.id), headers=superuser_token_headers)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["id"] == str(row.id)
    assert body["key"] == "tax_rate"
    assert body["numeric_value"] == "0.03"
    assert body["revision_no"] == 0

    missing = client.get(global_url(uuid.uuid7()), headers=superuser_token_headers)
    assert missing.status_code == 404
    assert error_detail(missing)["code"] == "not_found"


def test_seeded_parameter_is_editable_and_revision_starts_at_one(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    row = seeded(db, "tax_threshold")

    response = client.patch(
        global_url(row.id),
        headers=superuser_token_headers,
        json={
            "label": "个税起征点（调整）",
            "category": "tax",
            "numeric_value": "6000",
            "note": "政策调整",
            "base_revision_no": 0,
            "change_note": "起征点上调",
        },
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["key"] == "tax_threshold"
    assert body["label"] == "个税起征点（调整）"
    assert body["numeric_value"] == "6000"
    assert body["note"] == "政策调整"
    assert body["revision_no"] == 1

    db.refresh(row)
    assert row.numeric_value == 6000

    revisions = client.get(
        revisions_url(row.id), headers=superuser_token_headers
    ).json()
    assert revisions["count"] == 1
    assert revisions["data"][0]["version_no"] == 1
    assert revisions["data"][0]["change_note"] == "起征点上调"
    assert revisions["data"][0]["snapshot"] == {
        "key": "tax_threshold",
        "label": "个税起征点（调整）",
        "category": "tax",
        "value_type": "number",
        "numeric_value": "6000",
        "json_value": None,
        "display_order": 10,
        "is_active": True,
        "note": "政策调整",
    }

    stale = client.patch(
        global_url(row.id),
        headers=superuser_token_headers,
        json={"note": "过期修改", "base_revision_no": 0},
    )
    assert stale.status_code == 409, stale.text
    detail = error_detail(stale)
    assert detail["code"] == "config_revision_conflict"
    assert detail["field_errors"] == {
        "base_revision_no": "配置已被他人修改，请刷新后重试"
    }

    no_change = client.patch(
        global_url(row.id),
        headers=superuser_token_headers,
        json={"base_revision_no": 1},
    )
    assert no_change.status_code == 200, no_change.text
    assert no_change.json()["revision_no"] == 1


def test_json_value_edit_appends_a_revision(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    row = seeded(db, "hightemp_tier")
    tiers = [{"key": "outdoor", "label": "户外", "amount": 350}]

    response = client.patch(
        global_url(row.id),
        headers=superuser_token_headers,
        json={"json_value": tiers, "base_revision_no": 0},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["numeric_value"] is None
    assert body["json_value"] == tiers
    assert body["revision_no"] == 1

    db.refresh(row)
    assert row.json_value == tiers
    revision = db.exec(select(PayrollConfigRevision)).one()
    assert revision.snapshot["json_value"] == tiers
    assert revision.snapshot["value_type"] == "json"


def test_update_rejects_a_value_shape_mismatch(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    number_row = seeded(db, "tax_threshold")
    json_row = seeded(db, "confidentiality_tier")

    number_cases = (
        (number_row, {"json_value": [{"amount": 1}]}, "json_value"),
        (number_row, {"numeric_value": None}, "numeric_value"),
        (json_row, {"numeric_value": "1"}, "numeric_value"),
        (json_row, {"json_value": None}, "json_value"),
    )
    for row, extra, field in number_cases:
        response = client.patch(
            global_url(row.id),
            headers=superuser_token_headers,
            json={"base_revision_no": 0, **extra},
        )
        assert response.status_code == 409, (extra, response.text)
        detail = error_detail(response)
        assert detail["code"] == "invalid_global_param"
        assert detail["message"] == "参数值与值类型不匹配"
        assert field in detail["field_errors"]

    assert db.exec(select(PayrollConfigRevision)).all() == []
    db.refresh(number_row)
    assert number_row.numeric_value == 5000
    db.refresh(json_row)
    assert json_row.numeric_value is None


def test_update_rejects_immutable_and_null_metadata_fields(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    row = seeded(db, "tax_rate")

    for field, value in (
        ("key", "other_key"),
        ("value_type", "json"),
        ("id", str(uuid.uuid7())),
    ):
        response = client.patch(
            global_url(row.id),
            headers=superuser_token_headers,
            json={"base_revision_no": 0, field: value},
        )
        assert response.status_code == 422, (field, response.text)
        errors = response.json()["detail"]
        assert errors[0]["loc"][-1] == field
        assert errors[0]["msg"] == "该字段不可修改"

    for field in ("label", "category", "display_order", "is_active"):
        response = client.patch(
            global_url(row.id),
            headers=superuser_token_headers,
            json={"base_revision_no": 0, field: None},
        )
        assert response.status_code == 422, (field, response.text)

    unknown = client.patch(
        global_url(uuid.uuid7()),
        headers=superuser_token_headers,
        json={"label": "不存在", "base_revision_no": 0},
    )
    assert unknown.status_code == 404
    assert error_detail(unknown)["code"] == "not_found"


def test_deactivation_removes_the_key_from_formulas_with_a_stable_error(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    company = create_company(db)
    catalog_url = f"{FORMULAS}/catalog"

    def numeric_keys(body: dict[str, Any]) -> set[str]:
        return {
            item["key"]
            for item in body["numeric_parameters"]
            if item["kind"] == "global"
        }

    before = client.get(
        catalog_url,
        headers=superuser_token_headers,
        params={"company_id": str(company.id)},
    ).json()
    assert numeric_keys(before) == {"tax_threshold", "tax_rate", "social_rate"}

    valid_before = client.post(
        f"{FORMULAS}/validate",
        headers=superuser_token_headers,
        json={"field_key": "net", "formula": "{tax_threshold} * 2"},
    ).json()
    assert valid_before["valid"] is True

    row = seeded(db, "tax_threshold")
    response = client.patch(
        global_url(row.id),
        headers=superuser_token_headers,
        json={"is_active": False, "base_revision_no": 0},
    )
    assert response.status_code == 200, response.text
    assert response.json()["is_active"] is False

    after = client.get(
        catalog_url,
        headers=superuser_token_headers,
        params={"company_id": str(company.id)},
    ).json()
    assert "tax_threshold" not in numeric_keys(after)
    assert numeric_keys(after) == {"tax_rate", "social_rate"}

    invalid_after = client.post(
        f"{FORMULAS}/validate",
        headers=superuser_token_headers,
        json={"field_key": "net", "formula": "{tax_threshold} * 2"},
    )
    assert invalid_after.status_code == 200
    body = invalid_after.json()
    assert body["valid"] is False
    error = body["formula_errors"][0]
    assert error["code"] == "formula_unknown_parameter"
    assert error["field_key"] == "net"
    assert error["params"]["reference"] == "tax_threshold"


def test_revisions_are_listed_newest_first_and_scoped_to_their_parameter(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    first = seeded(db, "tax_rate")
    second = seeded(db, "social_rate")
    client.patch(
        global_url(first.id),
        headers=superuser_token_headers,
        json={"numeric_value": "0.05", "base_revision_no": 0},
    )
    client.patch(
        global_url(first.id),
        headers=superuser_token_headers,
        json={"label": "预设个税税率（新）", "base_revision_no": 1},
    )

    response = client.get(revisions_url(first.id), headers=superuser_token_headers)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["count"] == 2
    assert [item["version_no"] for item in body["data"]] == [2, 1]
    assert body["data"][0]["snapshot"]["label"] == "预设个税税率（新）"
    assert body["data"][1]["snapshot"]["numeric_value"] == "0.05"

    revision_id = body["data"][0]["id"]
    detail = client.get(
        revision_url(first.id, revision_id), headers=superuser_token_headers
    )
    assert detail.status_code == 200, detail.text
    assert detail.json()["id"] == revision_id

    wrong_scope = client.get(
        revision_url(second.id, revision_id), headers=superuser_token_headers
    )
    assert wrong_scope.status_code == 404
    assert error_detail(wrong_scope)["code"] == "not_found"


def test_there_is_no_hard_delete_endpoint(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    row = seeded(db, "social_rate")

    response = client.delete(global_url(row.id), headers=superuser_token_headers)

    assert response.status_code == 405, response.text
    assert seeded(db, "social_rate") is not None


def test_payroll_responses_are_not_cacheable(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    row = seeded(db, "tax_threshold")

    response = client.get(global_url(row.id), headers=superuser_token_headers)

    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"


def test_concurrent_updates_with_the_same_revision_conflict(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    row = seeded(db, "tax_rate")
    param_id = row.id
    start = Event()

    def relabel(label: str) -> tuple[str, str | int]:
        with Session(engine) as session:
            actor = session.exec(
                select(User).where(User.email == settings.FIRST_SUPERUSER)
            ).one()
            start.wait()
            try:
                updated = global_service.update_global_param(
                    session,
                    param_id,
                    GlobalParamUpdate(label=label, base_revision_no=0),
                    actor=actor,
                )
                return ("updated", updated.revision_no)
            except DomainError as error:
                session.rollback()
                return ("error", str(error.code))

    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = [pool.submit(relabel, label) for label in ("并发甲", "并发乙")]
        start.set()
        results = [future.result() for future in futures]

    assert sorted(results) == [
        ("error", "config_revision_conflict"),
        ("updated", 1),
    ]
    fetched = client.get(global_url(param_id), headers=superuser_token_headers).json()
    assert fetched["revision_no"] == 1
    assert len(db.exec(select(PayrollConfigRevision)).all()) == 1


def test_numeric_value_changes_mark_eligible_months_of_every_company_stale(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    first_company = create_company(db, company_code="C-FIRST")
    second_company = create_company(db, company_code="C-SECOND")
    current = current_payroll_month()
    first_month = create_payroll_month(
        db,
        company=first_company,
        month=current,
        status=PayrollMonthStatus.CALCULATED,
    )
    second_month = create_payroll_month(
        db,
        company=second_company,
        month=current,
        status=PayrollMonthStatus.CONFIRMED,
    )
    historical = create_payroll_month(
        db,
        company=first_company,
        month=shift_month(current, -1),
        status=PayrollMonthStatus.CALCULATED,
    )
    draft = create_payroll_month(
        db,
        company=first_company,
        month=shift_month(current, 1),
        status=PayrollMonthStatus.DRAFT,
    )
    row = seeded(db, "tax_rate")

    response = client.patch(
        global_url(row.id),
        headers=superuser_token_headers,
        json={"numeric_value": "0.05", "base_revision_no": 0},
    )
    assert response.status_code == 200, response.text

    for month in (first_month, second_month):
        db.refresh(month)
        assert month.config_stale is True
        assert month.config_stale_detail is not None
        assert month.config_stale_detail["entity_type"] == "payroll_global_param"
        assert month.config_stale_detail["entity_id"] == str(row.id)

    for month in (historical, draft):
        db.refresh(month)
        assert month.config_stale is False


def test_json_value_changes_mark_months_stale(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    company = create_company(db)
    month = create_payroll_month(
        db,
        company=company,
        month=current_payroll_month(),
        status=PayrollMonthStatus.CALCULATED,
    )
    row = seeded(db, "hightemp_tier")

    response = client.patch(
        global_url(row.id),
        headers=superuser_token_headers,
        json={
            "json_value": [{"key": "outdoor", "label": "户外", "amount": 350}],
            "base_revision_no": 0,
        },
    )
    assert response.status_code == 200, response.text

    db.refresh(month)
    assert month.config_stale is True


def test_display_only_changes_do_not_mark_months_stale(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    company = create_company(db)
    month = create_payroll_month(
        db,
        company=company,
        month=current_payroll_month(),
        status=PayrollMonthStatus.CALCULATED,
    )
    row = seeded(db, "tax_threshold")

    response = client.patch(
        global_url(row.id),
        headers=superuser_token_headers,
        json={
            "label": "个税起征点（显示）",
            "category": "tax",
            "display_order": 15,
            "note": "仅显示变更",
            "base_revision_no": 0,
        },
    )
    assert response.status_code == 200, response.text

    db.refresh(month)
    assert month.config_stale is False
