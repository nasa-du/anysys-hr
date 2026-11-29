"""System-wide salary field definition HTTP contract.

The seam is ``/api/v1/payroll/field-defs`` (spec sections 4.9, 5.7, 6.4,
6.8, and 12.3.5). Field definitions are shared by every company; the 32
system fields are seeded at startup and custom fields must be formula,
import, or fixed.
"""

import uuid
from typing import Any

from fastapi.testclient import TestClient
from sqlmodel import Session, select

from app.core.config import settings
from app.enums import PayrollMonthStatus, SalaryFieldCalcMode
from app.models import (
    CalcSchemeFormula,
    PayrollConfigRevision,
    PayrollGlobalParam,
    SalaryFieldDef,
)
from app.services.payroll.common import current_payroll_month
from tests.utils.factories import create_company
from tests.utils.payroll_factories import create_calc_scheme, create_payroll_month

FIELD_DEFS_URL = f"{settings.API_V1_STR}/payroll/field-defs/"

SYSTEM_FIELD_KEYS = [
    "base_pay",
    "hightemp",
    "performance",
    "overtime_pay_actual",
    "confidential",
    "social_sub",
    "noncompete_sub",
    "normal_pay",
    "paid_leave_pay",
    "ot_subsidy",
    "phone_allowance",
    "car_allowance",
    "other_addon",
    "production_bonus",
    "commission",
    "attendance_deduct",
    "admin_deduct",
    "addon_sum",
    "gross",
    "social_this",
    "tax",
    "paid_advance",
    "deduct_sum",
    "net",
    "weekday_full",
    "weekend_full",
    "weekday_attended",
    "weekend_attended",
    "paid_leave_days",
    "ot_weekday_hours",
    "ot_weekend_hours",
    "ot_holiday_hours",
]


def field_def_url(field_def_id: uuid.UUID | str) -> str:
    return f"{FIELD_DEFS_URL}{field_def_id}"


def revisions_url(field_def_id: uuid.UUID | str) -> str:
    return f"{field_def_url(field_def_id)}/revisions/"


def revision_url(field_def_id: uuid.UUID | str, revision_id: uuid.UUID | str) -> str:
    return f"{revisions_url(field_def_id)}{revision_id}"


def error_detail(response: Any) -> dict[str, Any]:
    return response.json()["detail"]


def test_field_def_endpoints_require_login(client: TestClient) -> None:
    field_def_id = uuid.uuid7()
    for method, url, kwargs in (
        ("get", FIELD_DEFS_URL, {}),
        ("post", FIELD_DEFS_URL, {"json": {}}),
        ("get", field_def_url(field_def_id), {}),
        ("patch", field_def_url(field_def_id), {"json": {}}),
        ("get", revisions_url(field_def_id), {}),
        ("get", revision_url(field_def_id, uuid.uuid7()), {}),
    ):
        response = getattr(client, method)(url, **kwargs)
        assert response.status_code == 401, (method, url, response.text)
        assert response.json() == {"detail": "未登录或登录状态已过期"}


def test_list_returns_the_32_system_fields_in_global_order(
    client: TestClient, superuser_token_headers: dict[str, str]
) -> None:
    response = client.get(FIELD_DEFS_URL, headers=superuser_token_headers)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["count"] == 32
    fields = body["data"]
    assert [field["field_key"] for field in fields] == SYSTEM_FIELD_KEYS
    assert [field["display_order"] for field in fields] == list(range(10, 330, 10))
    assert {field["category"] for field in fields} == {
        "earning",
        "addon",
        "deduction",
        "total",
        "reference",
    }
    assert all(field["is_system"] for field in fields)
    assert all(field["is_active"] and field["visible"] for field in fields)
    assert all(field["revision_no"] == 0 for field in fields)
    assert all(
        field["source_key"] is None or isinstance(field["source_key"], str)
        for field in fields
    )

    by_key = {field["field_key"]: field for field in fields}
    assert by_key["base_pay"]["label"] == "基本工资(实)"
    assert by_key["base_pay"]["format"] == "money"
    assert by_key["base_pay"]["default_formula"].startswith("ROUND(")
    assert by_key["net"]["system_default_formula"] == ("ROUND(gross + deduct_sum, 2)")
    assert by_key["hightemp"]["system_default_formula"] is None
    assert by_key["hightemp"]["calc_mode"] == "plan"
    assert by_key["hightemp"]["source_key"] == "hightemp_subsidy"
    assert by_key["weekday_full"]["format"] == "days"
    assert by_key["ot_holiday_hours"]["format"] == "hours"
    assert by_key["phone_allowance"]["format"] == "money"


def test_list_supports_filters_search_and_pagination(
    client: TestClient, superuser_token_headers: dict[str, str]
) -> None:
    def keys(**params: Any) -> list[str]:
        response = client.get(
            FIELD_DEFS_URL, headers=superuser_token_headers, params=params
        )
        assert response.status_code == 200, response.text
        return [item["field_key"] for item in response.json()["data"]]

    assert keys(category="reference") == [
        "weekday_full",
        "weekend_full",
        "weekday_attended",
        "weekend_attended",
        "paid_leave_days",
        "ot_weekday_hours",
        "ot_weekend_hours",
        "ot_holiday_hours",
    ]
    assert keys(calc_mode="plan") == [
        "hightemp",
        "confidential",
        "social_sub",
        "noncompete_sub",
    ]
    assert len(keys(calc_mode="formula")) == 10
    assert len(keys(calc_mode="import")) == 18
    assert keys(keyword="加班") == [
        "overtime_pay_actual",
        "ot_subsidy",
        "ot_weekday_hours",
        "ot_weekend_hours",
        "ot_holiday_hours",
    ]
    assert keys(keyword="base_pay") == ["base_pay"]
    assert keys(visible=False) == []
    assert keys(is_active=False) == []

    page = client.get(
        FIELD_DEFS_URL,
        headers=superuser_token_headers,
        params={"skip": 1, "limit": 2},
    ).json()
    assert page["count"] == 32
    assert [item["field_key"] for item in page["data"]] == [
        "hightemp",
        "performance",
    ]

    for params in ({"skip": -1}, {"limit": 501}, {"limit": 0}):
        response = client.get(
            FIELD_DEFS_URL, headers=superuser_token_headers, params=params
        )
        assert response.status_code == 422, response.text


def test_read_returns_format_and_rejects_unknown_ids(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    row = db.exec(select(SalaryFieldDef).where(SalaryFieldDef.field_key == "net")).one()

    response = client.get(field_def_url(row.id), headers=superuser_token_headers)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["field_key"] == "net"
    assert body["label"] == "实发工资"
    assert body["system_default_formula"] == "ROUND(gross + deduct_sum, 2)"
    assert body["category"] == "total"
    assert body["calc_mode"] == "formula"
    assert body["format"] == "money"
    assert body["revision_no"] == 0

    missing = client.get(field_def_url(uuid.uuid7()), headers=superuser_token_headers)
    assert missing.status_code == 404
    assert error_detail(missing)["code"] == "not_found"


def test_there_is_no_hard_delete_endpoint(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    row = db.exec(select(SalaryFieldDef).where(SalaryFieldDef.field_key == "tax")).one()

    response = client.delete(field_def_url(row.id), headers=superuser_token_headers)

    assert response.status_code == 405, response.text
    assert db.get(SalaryFieldDef, row.id) is not None


def test_payroll_responses_are_not_cacheable(
    client: TestClient, superuser_token_headers: dict[str, str]
) -> None:
    response = client.get(FIELD_DEFS_URL, headers=superuser_token_headers)

    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"


def payload(**overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "field_key": "meal_allowance",
        "label": "餐补",
        "category": "addon",
        "calc_mode": "fixed",
        "fixed_value": "200.00",
        "note": "每月固定餐补",
        **overrides,
    }
    return body


def create_field(
    client: TestClient,
    headers: dict[str, str],
    **overrides: Any,
) -> dict[str, Any]:
    response = client.post(FIELD_DEFS_URL, headers=headers, json=payload(**overrides))
    assert response.status_code == 201, response.text
    return response.json()


def test_create_custom_fixed_field_appends_revision_one(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    created = create_field(client, superuser_token_headers)

    assert created["field_key"] == "meal_allowance"
    assert created["label"] == "餐补"
    assert created["system_default_formula"] is None
    assert created["category"] == "addon"
    assert created["calc_mode"] == "fixed"
    assert created["source_key"] is None
    assert created["fixed_value"] == "200.00"
    assert created["default_formula"] is None
    assert created["display_order"] == 330
    assert created["visible"] is True
    assert created["is_system"] is False
    assert created["is_active"] is True
    assert created["format"] == "money"
    assert created["revision_no"] == 1

    row = db.exec(
        select(SalaryFieldDef).where(SalaryFieldDef.field_key == "meal_allowance")
    ).one()
    assert row.fixed_value == 200
    revision = db.exec(
        select(PayrollConfigRevision).where(PayrollConfigRevision.entity_id == row.id)
    ).one()
    assert revision.entity_type == "salary_field_def"
    assert revision.version_no == 1
    assert revision.snapshot == {
        "field_key": "meal_allowance",
        "label": "餐补",
        "category": "addon",
        "calc_mode": "fixed",
        "source_key": None,
        "fixed_value": "200.00",
        "default_formula": None,
        "display_order": 330,
        "visible": True,
        "is_system": False,
        "is_active": True,
        "note": "每月固定餐补",
    }


def test_create_custom_formula_field_requires_a_non_empty_default(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    created = create_field(
        client,
        superuser_token_headers,
        field_key="meal_formula",
        label="餐补公式",
        calc_mode="formula",
        fixed_value=None,
        default_formula="ROUND(base_salary * 0.02, 2)",
        category="addon",
    )

    assert created["calc_mode"] == "formula"
    assert created["default_formula"] == "ROUND(base_salary * 0.02, 2)"
    assert created["fixed_value"] is None
    assert created["format"] == "money"

    for formula in (None, "", "   "):
        response = client.post(
            FIELD_DEFS_URL,
            headers=superuser_token_headers,
            json=payload(
                field_key="meal_blank",
                label="空公式餐补",
                calc_mode="formula",
                fixed_value=None,
                default_formula=formula,
            ),
        )
        assert response.status_code == 409, (formula, response.text)
        detail = error_detail(response)
        assert detail["code"] == "invalid_field_def"
        assert "default_formula" in detail["field_errors"]

    assert db.exec(select(PayrollConfigRevision)).all() != []


def test_create_custom_fixed_reference_field_uses_compact_value(
    client: TestClient, superuser_token_headers: dict[str, str]
) -> None:
    created = create_field(
        client,
        superuser_token_headers,
        field_key="safety_bonus",
        label="安全奖",
        category="reference",
        calc_mode="fixed",
        fixed_value="1.2500",
    )

    assert created["format"] == "number"
    assert created["fixed_value"] == "1.25"
    assert created["category"] == "reference"


def test_create_custom_import_field_uses_its_key_as_source(
    client: TestClient, superuser_token_headers: dict[str, str]
) -> None:
    created = create_field(
        client,
        superuser_token_headers,
        field_key="meal_card",
        label="餐卡",
        calc_mode="import",
        fixed_value=None,
        default_formula=None,
    )

    assert created["calc_mode"] == "import"
    assert created["source_key"] == "meal_card"
    assert created["default_formula"] is None
    assert created["fixed_value"] is None
    assert created["format"] == "money"

    duplicate_source = client.post(
        FIELD_DEFS_URL,
        headers=superuser_token_headers,
        json=payload(
            field_key="phone_allowance",
            label="话费别名",
            calc_mode="import",
            fixed_value=None,
        ),
    )
    assert duplicate_source.status_code == 409, duplicate_source.text


def test_create_rejects_invalid_custom_field_shapes(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    invalid_cases = [
        ({"calc_mode": "plan", "fixed_value": None}, 409, "invalid_field_def"),
        (
            {"field_key": "meal_fixed_blank", "fixed_value": None},
            409,
            "invalid_field_def",
        ),
        (
            {"fixed_value": "200.001"},
            409,
            "invalid_field_def",
        ),
        (
            {
                "calc_mode": "formula",
                "default_formula": "ROUND(base_salary * 0.01, 2)",
            },
            409,
            "invalid_field_def",
        ),
        (
            {
                "calc_mode": "import",
                "fixed_value": None,
                "default_formula": "base_salary",
            },
            409,
            "invalid_field_def",
        ),
        (
            {
                "calc_mode": "formula",
                "fixed_value": None,
                "default_formula": "unknown_field * 2",
            },
            409,
            "formula_invalid",
        ),
        (
            {
                "calc_mode": "formula",
                "fixed_value": None,
                "default_formula": "meal_self * 2",
                "field_key": "meal_self",
            },
            409,
            "formula_invalid",
        ),
        ({"field_key": "MealAllowance"}, 422, None),
        ({"field_key": "1meal"}, 422, None),
        ({"field_key": "meal-allowance"}, 422, None),
        ({"field_key": ""}, 422, None),
        ({"field_key": "a" * 65}, 422, None),
        ({"label": ""}, 422, None),
        ({"note": "长" * 501}, 422, None),
        ({"display_order": -1}, 422, None),
        ({"category": "bonus"}, 422, None),
        ({"calc_mode": "variable"}, 422, None),
        ({"source_key": "x"}, 422, None),
        ({"is_system": True}, 422, None),
    ]
    for overrides, status, code in invalid_cases:
        response = client.post(
            FIELD_DEFS_URL,
            headers=superuser_token_headers,
            json=payload(**overrides),
        )
        assert response.status_code == status, (overrides, response.text)
        if code is not None:
            detail = error_detail(response)
            assert detail["code"] == code, (overrides, detail)

    assert len(db.exec(select(SalaryFieldDef)).all()) == 32


def test_create_rejects_reserved_duplicate_and_conflicting_keys_and_labels(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    for key in (
        "sum",
        "if",
        "base_salary",
        "min_wage",
        "tax_threshold",
        "confidentiality_tier",
        "net",
    ):
        response = client.post(
            FIELD_DEFS_URL,
            headers=superuser_token_headers,
            json=payload(field_key=key),
        )
        assert response.status_code == 409, (key, response.text)
        detail = error_detail(response)
        assert detail["code"] == "invalid_field_def"
        assert "field_key" in detail["field_errors"]

    duplicate_label = client.post(
        FIELD_DEFS_URL,
        headers=superuser_token_headers,
        json=payload(field_key="meal_other", label="基本工资(实)"),
    )
    assert duplicate_label.status_code == 409, duplicate_label.text
    detail = error_detail(duplicate_label)
    assert detail["code"] == "invalid_field_def"
    assert detail["field_errors"] == {"label": "字段名已存在"}

    inactive = SalaryFieldDef(
        field_key="old_subsidy",
        label="旧补贴",
        category="addon",
        calc_mode=SalaryFieldCalcMode.FIXED,
        fixed_value=10,
        is_active=False,
    )
    db.add(inactive)
    db.commit()

    reused_label = client.post(
        FIELD_DEFS_URL,
        headers=superuser_token_headers,
        json=payload(field_key="new_subsidy", label="旧补贴"),
    )
    assert reused_label.status_code == 409, reused_label.text
    assert error_detail(reused_label)["code"] == "invalid_field_def"

    threshold = db.exec(
        select(PayrollGlobalParam).where(PayrollGlobalParam.key == "tax_threshold")
    ).one()
    threshold.is_active = False
    db.add(threshold)
    db.commit()
    inactive_param_key = client.post(
        FIELD_DEFS_URL,
        headers=superuser_token_headers,
        json=payload(field_key="tax_threshold", label="起征点字段"),
    )
    assert inactive_param_key.status_code == 409, inactive_param_key.text
    assert error_detail(inactive_param_key)["code"] == "invalid_field_def"


def test_custom_formula_default_must_not_break_non_overriding_schemes(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    company = create_company(db)
    create_calc_scheme(db, company=company)

    broken = client.post(
        FIELD_DEFS_URL,
        headers=superuser_token_headers,
        json=payload(
            field_key="meal_broken",
            label="坏公式餐补",
            calc_mode="formula",
            fixed_value=None,
            default_formula="ROUND(not_a_field, 2)",
        ),
    )
    assert broken.status_code == 409, broken.text
    detail = error_detail(broken)
    assert detail["code"] == "formula_invalid"
    assert detail["formula_errors"][0]["code"] == "formula_unknown_field"
    assert detail["formula_errors"][0]["field_key"] == "meal_broken"

    valid = create_field(
        client,
        superuser_token_headers,
        field_key="meal_ok",
        label="好公式餐补",
        calc_mode="formula",
        fixed_value=None,
        default_formula="ROUND(base_salary * 0.02, 2)",
    )
    assert valid["revision_no"] == 1
    assert any(
        warning["code"] == "category_coverage_missing" for warning in valid["warnings"]
    )


def test_update_custom_field_appends_revisions_and_keeps_identity(
    client: TestClient, superuser_token_headers: dict[str, str]
) -> None:
    created = create_field(
        client,
        superuser_token_headers,
        field_key="meal_formula",
        label="餐补公式",
        calc_mode="formula",
        fixed_value=None,
        default_formula="ROUND(base_salary * 0.02, 2)",
    )

    response = client.patch(
        field_def_url(created["id"]),
        headers=superuser_token_headers,
        json={
            "label": "餐补公式（新）",
            "default_formula": "=ROUND(base_salary * 0.03, 2)",
            "display_order": 500,
            "visible": False,
            "note": "比例调整",
            "base_revision_no": 1,
            "change_note": "调比例",
        },
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["field_key"] == "meal_formula"
    assert body["category"] == "addon"
    assert body["calc_mode"] == "formula"
    assert body["label"] == "餐补公式（新）"
    assert body["default_formula"] == "ROUND(base_salary * 0.03, 2)"
    assert body["display_order"] == 500
    assert body["visible"] is False
    assert body["note"] == "比例调整"
    assert body["revision_no"] == 2
    assert body["is_active"] is True

    for field, value in (
        ("field_key", "other_key"),
        ("category", "earning"),
        ("calc_mode", "fixed"),
        ("source_key", "x"),
        ("is_system", True),
        ("id", str(uuid.uuid7())),
    ):
        immutable = client.patch(
            field_def_url(created["id"]),
            headers=superuser_token_headers,
            json={"base_revision_no": 2, field: value},
        )
        assert immutable.status_code == 422, (field, immutable.text)
        errors = immutable.json()["detail"]
        assert errors[0]["loc"][-1] == field
        assert errors[0]["msg"] == "该字段不可修改"

    for field in ("label", "display_order", "visible", "is_active"):
        null_metadata = client.patch(
            field_def_url(created["id"]),
            headers=superuser_token_headers,
            json={"base_revision_no": 2, field: None},
        )
        assert null_metadata.status_code == 422, (field, null_metadata.text)

    stale = client.patch(
        field_def_url(created["id"]),
        headers=superuser_token_headers,
        json={"label": "过期", "base_revision_no": 1},
    )
    assert stale.status_code == 409, stale.text
    assert error_detail(stale)["code"] == "config_revision_conflict"

    no_change = client.patch(
        field_def_url(created["id"]),
        headers=superuser_token_headers,
        json={"base_revision_no": 2},
    )
    assert no_change.status_code == 200, no_change.text
    assert no_change.json()["revision_no"] == 2

    revisions = client.get(
        revisions_url(created["id"]), headers=superuser_token_headers
    ).json()
    assert revisions["count"] == 2
    assert [item["version_no"] for item in revisions["data"]] == [2, 1]
    assert revisions["data"][0]["change_note"] == "调比例"
    assert revisions["data"][0]["snapshot"]["label"] == "餐补公式（新）"
    assert revisions["data"][0]["snapshot"]["default_formula"] == (
        "ROUND(base_salary * 0.03, 2)"
    )
    assert revisions["data"][0]["snapshot"]["visible"] is False

    revision_id = revisions["data"][0]["id"]
    detail = client.get(
        revision_url(created["id"], revision_id), headers=superuser_token_headers
    )
    assert detail.status_code == 200, detail.text
    assert detail.json()["id"] == revision_id


def test_system_fields_can_be_hidden_but_not_deactivated(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    row = db.exec(select(SalaryFieldDef).where(SalaryFieldDef.field_key == "net")).one()

    hidden = client.patch(
        field_def_url(row.id),
        headers=superuser_token_headers,
        json={
            "visible": False,
            "label": "实发工资（隐藏）",
            "display_order": 245,
            "base_revision_no": 0,
        },
    )
    assert hidden.status_code == 200, hidden.text
    body = hidden.json()
    assert body["visible"] is False
    assert body["label"] == "实发工资（隐藏）"
    assert body["display_order"] == 245
    assert body["is_system"] is True
    assert body["revision_no"] == 1

    deactivate = client.patch(
        field_def_url(row.id),
        headers=superuser_token_headers,
        json={"is_active": False, "base_revision_no": 1},
    )
    assert deactivate.status_code == 409, deactivate.text
    detail = error_detail(deactivate)
    assert detail["code"] == "invalid_field_def"
    assert detail["field_errors"] == {"is_active": "系统字段不能停用，只能隐藏"}

    reuse_label = client.post(
        FIELD_DEFS_URL,
        headers=superuser_token_headers,
        json=payload(field_key="net_copy", label="基本工资(实)"),
    )
    assert reuse_label.status_code == 409, reuse_label.text

    hidden_list = client.get(
        FIELD_DEFS_URL,
        headers=superuser_token_headers,
        params={"visible": False, "category": "total"},
    ).json()
    assert [item["field_key"] for item in hidden_list["data"]] == ["net"]


def test_referenced_custom_field_cannot_be_deactivated(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    company = create_company(db)
    scheme = create_calc_scheme(
        db, company=company, calc_code="STD", calc_name="标准方案"
    )
    created = create_field(
        client,
        superuser_token_headers,
        field_key="meal_formula",
        label="餐补公式",
        calc_mode="formula",
        fixed_value=None,
        default_formula="ROUND(base_salary * 0.02, 2)",
    )
    net_row = db.exec(
        select(SalaryFieldDef).where(SalaryFieldDef.field_key == "net")
    ).one()
    db.add(
        CalcSchemeFormula(
            calc_scheme_id=scheme.id,
            field_def_id=net_row.id,
            formula_expr="ROUND(gross + deduct_sum + meal_formula, 2)",
        )
    )
    db.commit()

    blocked = client.patch(
        field_def_url(created["id"]),
        headers=superuser_token_headers,
        json={"is_active": False, "base_revision_no": 1},
    )
    assert blocked.status_code == 409, blocked.text
    detail = error_detail(blocked)
    assert detail["code"] == "deactivate_blocked"
    assert detail["blocker_count"] == 1
    assert detail["blockers"][0]["type"] == "calc_scheme"
    assert detail["blockers"][0]["code"] == "STD"
    assert detail["field_errors"] == {"is_active": "仍有 1 个计算方案引用该字段"}

    scheme.is_active = False
    db.add(scheme)
    db.commit()

    deactivated = client.patch(
        field_def_url(created["id"]),
        headers=superuser_token_headers,
        json={"is_active": False, "base_revision_no": 1},
    )
    assert deactivated.status_code == 200, deactivated.text
    assert deactivated.json()["is_active"] is False

    reactivated = client.patch(
        field_def_url(created["id"]),
        headers=superuser_token_headers,
        json={"is_active": True, "base_revision_no": 2},
    )
    assert reactivated.status_code == 200, reactivated.text
    assert reactivated.json()["is_active"] is True


def test_field_default_formula_change_cannot_break_a_non_overriding_scheme(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    company = create_company(db)
    scheme = create_calc_scheme(db, company=company, calc_code="STD")
    created = create_field(
        client,
        superuser_token_headers,
        field_key="meal_formula",
        label="餐补公式",
        calc_mode="formula",
        fixed_value=None,
        default_formula="ROUND(base_salary * 0.02, 2)",
    )

    broken = client.patch(
        field_def_url(created["id"]),
        headers=superuser_token_headers,
        json={
            "default_formula": "ROUND(not_a_field, 2)",
            "base_revision_no": 1,
        },
    )
    assert broken.status_code == 409, broken.text
    detail = error_detail(broken)
    assert detail["code"] == "formula_invalid"
    error = detail["formula_errors"][0]
    assert error["code"] == "formula_unknown_field"
    assert error["field_key"] == "meal_formula"

    net_row = db.exec(
        select(SalaryFieldDef).where(SalaryFieldDef.field_key == "net")
    ).one()
    db.add(
        CalcSchemeFormula(
            calc_scheme_id=scheme.id,
            field_def_id=net_row.id,
            formula_expr="ROUND(gross + deduct_sum + meal_formula, 2)",
        )
    )
    db.commit()

    cycle = client.patch(
        field_def_url(created["id"]),
        headers=superuser_token_headers,
        json={
            "default_formula": "ROUND(net * 0.03, 2)",
            "base_revision_no": 1,
        },
    )
    assert cycle.status_code == 409, cycle.text
    cycle_detail = error_detail(cycle)
    assert cycle_detail["code"] == "formula_invalid"
    cycle_error = cycle_detail["formula_errors"][0]
    assert cycle_error["code"] == "formula_cycle"
    assert cycle_error["params"]["calc_code"] == scheme.calc_code
    assert "meal_formula" in cycle_error["params"]["path"]

    valid = client.patch(
        field_def_url(created["id"]),
        headers=superuser_token_headers,
        json={
            "default_formula": "ROUND(base_salary * 0.025, 2)",
            "base_revision_no": 1,
        },
    )
    assert valid.status_code == 200, valid.text
    assert valid.json()["revision_no"] == 2


def test_field_shape_updates_are_validated(
    client: TestClient, superuser_token_headers: dict[str, str]
) -> None:
    fixed = create_field(client, superuser_token_headers)
    formula = create_field(
        client,
        superuser_token_headers,
        field_key="meal_formula",
        label="餐补公式",
        calc_mode="formula",
        fixed_value=None,
        default_formula="ROUND(base_salary * 0.02, 2)",
    )
    imported = create_field(
        client,
        superuser_token_headers,
        field_key="meal_card",
        label="餐卡",
        calc_mode="import",
        fixed_value=None,
    )

    for field_id, body in (
        (fixed["id"], {"default_formula": "base_salary"}),
        (formula["id"], {"fixed_value": "12.00"}),
        (imported["id"], {"default_formula": "base_salary"}),
        (fixed["id"], {"fixed_value": "200.001"}),
        (formula["id"], {"default_formula": None}),
        (fixed["id"], {"fixed_value": None}),
    ):
        response = client.patch(
            field_def_url(field_id),
            headers=superuser_token_headers,
            json={"base_revision_no": 1, **body},
        )
        assert response.status_code == 409, (field_id, body, response.text)
        assert error_detail(response)["code"] == "invalid_field_def"


def test_system_default_can_be_emptied_only_when_no_scheme_uses_it(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    row = db.exec(select(SalaryFieldDef).where(SalaryFieldDef.field_key == "net")).one()

    cleared = client.patch(
        field_def_url(row.id),
        headers=superuser_token_headers,
        json={"default_formula": None, "base_revision_no": 0},
    )
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["default_formula"] is None

    company = create_company(db)
    scheme = client.post(
        f"{settings.API_V1_STR}/payroll/calc-schemes/",
        headers=superuser_token_headers,
        json={
            "company_id": str(company.id),
            "calc_code": "STD",
            "calc_name": "标准计算方案",
        },
    )
    assert scheme.status_code == 409, scheme.text
    detail = error_detail(scheme)
    assert detail["code"] == "formula_invalid"
    assert any(error["field_key"] == "net" for error in detail["formula_errors"])


def test_value_affecting_field_changes_mark_current_months_stale(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    company = create_company(db)
    current = create_payroll_month(
        db,
        company=company,
        month=current_payroll_month(),
        status=PayrollMonthStatus.CALCULATED,
    )
    created = create_field(
        client,
        superuser_token_headers,
        field_key="meal_formula",
        label="餐补公式",
        calc_mode="formula",
        fixed_value=None,
        default_formula="ROUND(base_salary * 0.02, 2)",
    )

    display_only = client.patch(
        field_def_url(created["id"]),
        headers=superuser_token_headers,
        json={
            "label": "餐补公式（显示）",
            "display_order": 700,
            "visible": False,
            "note": "仅显示",
            "base_revision_no": 1,
        },
    )
    assert display_only.status_code == 200, display_only.text
    db.refresh(current)
    assert current.config_stale is False

    value_change = client.patch(
        field_def_url(created["id"]),
        headers=superuser_token_headers,
        json={
            "default_formula": "ROUND(base_salary * 0.03, 2)",
            "base_revision_no": 2,
        },
    )
    assert value_change.status_code == 200, value_change.text
    db.refresh(current)
    assert current.config_stale is True
    assert current.config_stale_detail is not None
    assert current.config_stale_detail["entity_type"] == "salary_field_def"
    assert current.config_stale_detail["entity_id"] == created["id"]


def test_update_rejects_unknown_and_wrong_scope_revisions(
    client: TestClient, superuser_token_headers: dict[str, str]
) -> None:
    first = create_field(client, superuser_token_headers)
    second = create_field(
        client,
        superuser_token_headers,
        field_key="meal_other",
        label="其他餐补",
    )
    client.patch(
        field_def_url(first["id"]),
        headers=superuser_token_headers,
        json={"note": "第一次", "base_revision_no": 1},
    )
    revision_id = client.get(
        revisions_url(first["id"]), headers=superuser_token_headers
    ).json()["data"][0]["id"]

    wrong_scope = client.get(
        revision_url(second["id"], revision_id),
        headers=superuser_token_headers,
    )
    assert wrong_scope.status_code == 404
    assert error_detail(wrong_scope)["code"] == "not_found"

    unknown = client.patch(
        field_def_url(uuid.uuid7()),
        headers=superuser_token_headers,
        json={"note": "不存在", "base_revision_no": 0},
    )
    assert unknown.status_code == 404
    assert error_detail(unknown)["code"] == "not_found"
