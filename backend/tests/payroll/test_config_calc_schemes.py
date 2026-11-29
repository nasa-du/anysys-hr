"""Calculation scheme and formula-override HTTP contract.

The seam is ``/api/v1/payroll/calc-schemes`` (spec sections 4.4, 4.5, 5.3,
5.8, 6.8, 6.10, and 12.3.2). A scheme is a company-scoped named container of
formula overrides only; PUT replaces the full override set and omission deletes.
"""

import re
import uuid
from typing import Any

from fastapi.testclient import TestClient
from sqlmodel import Session, select

from app.core.config import settings
from app.enums import PayrollMonthStatus, SalaryFieldCalcMode
from app.models import (
    CalcSchemeFormula,
    CompensationComposition,
    PayrollConfigRevision,
    SalaryFieldDef,
)
from app.services.payroll.common import current_payroll_month
from tests.utils.factories import (
    create_company,
    create_department,
    create_employee,
    create_position,
)
from tests.utils.payroll_factories import (
    create_payroll_month,
    create_position_assembly,
    create_workday_param,
)

CALC_SCHEMES_URL = f"{settings.API_V1_STR}/payroll/calc-schemes/"
FORMULAS = f"{settings.API_V1_STR}/payroll/formulas"


def scheme_url(scheme_id: uuid.UUID | str) -> str:
    return f"{CALC_SCHEMES_URL}{scheme_id}"


def formulas_url(scheme_id: uuid.UUID | str) -> str:
    return f"{scheme_url(scheme_id)}/formulas/"


def revisions_url(scheme_id: uuid.UUID | str) -> str:
    return f"{scheme_url(scheme_id)}/revisions/"


def revision_url(scheme_id: uuid.UUID | str, revision_id: uuid.UUID | str) -> str:
    return f"{revisions_url(scheme_id)}{revision_id}"


def error_detail(response: Any) -> dict[str, Any]:
    return response.json()["detail"]


def payload(company_id: uuid.UUID | str, **overrides: Any) -> dict[str, Any]:
    body: dict[str, Any] = {
        "company_id": str(company_id),
        "calc_code": "STD",
        "calc_name": "标准计算方案",
        "note": "默认覆盖集合",
        "is_active": True,
        **overrides,
    }
    return body


def create_scheme(
    client: TestClient,
    headers: dict[str, str],
    company_id: uuid.UUID | str,
    **overrides: Any,
) -> dict[str, Any]:
    response = client.post(
        CALC_SCHEMES_URL,
        headers=headers,
        json=payload(company_id, **overrides),
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_calc_scheme_endpoints_require_login(client: TestClient) -> None:
    scheme_id = uuid.uuid7()
    for method, url, kwargs in (
        ("get", CALC_SCHEMES_URL, {}),
        ("post", CALC_SCHEMES_URL, {"json": {}}),
        ("get", scheme_url(scheme_id), {}),
        ("patch", scheme_url(scheme_id), {"json": {}}),
        ("get", formulas_url(scheme_id), {}),
        ("put", formulas_url(scheme_id), {"json": {}}),
        ("get", revisions_url(scheme_id), {}),
        ("get", revision_url(scheme_id, uuid.uuid7()), {}),
    ):
        response = getattr(client, method)(url, **kwargs)
        assert response.status_code == 401, (method, url, response.text)
        assert response.json() == {"detail": "未登录或登录状态已过期"}


def test_create_scheme_normalizes_code_and_appends_revision_one(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    company = create_company(db)

    created = create_scheme(
        client, superuser_token_headers, company.id, calc_code=" std "
    )

    assert created["company_id"] == str(company.id)
    assert created["calc_code"] == "STD"
    assert created["calc_name"] == "标准计算方案"
    assert created["is_active"] is True
    assert created["note"] == "默认覆盖集合"
    assert created["revision_no"] == 1
    assert created["override_count"] == 0
    assert created["position_count"] == 0

    revisions = client.get(
        revisions_url(created["id"]), headers=superuser_token_headers
    ).json()
    assert revisions["count"] == 1
    snapshot = revisions["data"][0]["snapshot"]
    assert snapshot["calc_code"] == "STD"
    assert snapshot["calc_name"] == "标准计算方案"
    assert snapshot["is_active"] is True
    assert snapshot["engine_version"] == "1.0.0"
    assert re.fullmatch(r"[0-9a-f]{64}", snapshot["formula_hash"])
    assert snapshot["overrides"] == []
    assert snapshot["effective_formulas"]["base_pay"].startswith("ROUND(")
    assert snapshot["effective_formulas"]["net"] == "ROUND(gross + deduct_sum, 2)"
    assert snapshot["default_formulas"]["net"] == "ROUND(gross + deduct_sum, 2)"


def test_create_rejects_duplicates_and_invalid_shapes(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    company = create_company(db)
    create_scheme(client, superuser_token_headers, company.id)

    duplicate = client.post(
        CALC_SCHEMES_URL,
        headers=superuser_token_headers,
        json=payload(company.id, calc_code="std", calc_name="重复方案"),
    )
    assert duplicate.status_code == 409, duplicate.text
    detail = error_detail(duplicate)
    assert detail["code"] == "duplicate_code"
    assert detail["field_errors"] == {"calc_code": "计算方案编码已存在"}

    for overrides in (
        {"calc_code": ""},
        {"calc_code": "A" * 33},
        {"calc_code": "ST D"},
        {"calc_code": "标准"},
        {"calc_name": ""},
        {"calc_name": "名" * 101},
        {"note": "长" * 501},
        {"is_active": None},
        {"field_key": "net"},
    ):
        response = client.post(
            CALC_SCHEMES_URL,
            headers=superuser_token_headers,
            json=payload(company.id, **overrides),
        )
        assert response.status_code == 422, (overrides, response.text)

    missing_company = client.post(
        CALC_SCHEMES_URL,
        headers=superuser_token_headers,
        json=payload(uuid.uuid7(), calc_code="MISS"),
    )
    assert missing_company.status_code == 404
    assert error_detail(missing_company)["code"] == "not_found"


def test_list_supports_filters_search_and_pagination(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    company = create_company(db)
    other_company = create_company(db)
    create_scheme(
        client,
        superuser_token_headers,
        company.id,
        calc_code="STD",
        calc_name="标准方案",
    )
    create_scheme(
        client,
        superuser_token_headers,
        company.id,
        calc_code="ALT",
        calc_name="替代方案",
        is_active=False,
    )
    create_scheme(
        client,
        superuser_token_headers,
        other_company.id,
        calc_code="OTHER",
        calc_name="其他公司",
    )

    def keys(**params: Any) -> list[str]:
        response = client.get(
            CALC_SCHEMES_URL,
            headers=superuser_token_headers,
            params={"company_id": str(company.id), **params},
        )
        assert response.status_code == 200, response.text
        return [item["calc_code"] for item in response.json()["data"]]

    assert keys() == ["ALT", "STD"]
    assert keys(keyword="替代") == ["ALT"]
    assert keys(keyword="STD") == ["STD"]
    assert keys(is_active=True) == ["STD"]
    assert keys(is_active=False) == ["ALT"]

    page = client.get(
        CALC_SCHEMES_URL,
        headers=superuser_token_headers,
        params={"company_id": str(company.id), "skip": 0, "limit": 1},
    ).json()
    assert page["count"] == 2
    assert [item["calc_code"] for item in page["data"]] == ["ALT"]

    for params in ({"skip": -1}, {"limit": 501}, {"limit": 0}):
        response = client.get(
            CALC_SCHEMES_URL,
            headers=superuser_token_headers,
            params={"company_id": str(company.id), **params},
        )
        assert response.status_code == 422, response.text

    missing_company = client.get(
        CALC_SCHEMES_URL,
        headers=superuser_token_headers,
        params={"company_id": str(uuid.uuid7())},
    )
    assert missing_company.status_code == 404


def test_read_returns_counts_and_rejects_unknown_ids(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    company = create_company(db)
    scheme = create_scheme(client, superuser_token_headers, company.id)
    field = db.exec(
        select(SalaryFieldDef).where(SalaryFieldDef.field_key == "net")
    ).one()
    db.add(
        CalcSchemeFormula(
            calc_scheme_id=uuid.UUID(scheme["id"]),
            field_def_id=field.id,
            formula_expr="gross + 100",
        )
    )
    db.commit()

    response = client.get(scheme_url(scheme["id"]), headers=superuser_token_headers)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["calc_code"] == "STD"
    assert body["override_count"] == 1
    assert body["revision_no"] == 1

    missing = client.get(scheme_url(uuid.uuid7()), headers=superuser_token_headers)
    assert missing.status_code == 404
    assert error_detail(missing)["code"] == "not_found"


def test_patch_updates_metadata_with_optimistic_revision_check(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    company = create_company(db)
    scheme = create_scheme(client, superuser_token_headers, company.id)

    response = client.patch(
        scheme_url(scheme["id"]),
        headers=superuser_token_headers,
        json={
            "calc_name": "标准方案（新）",
            "note": "调整",
            "base_revision_no": 1,
            "change_note": "更名",
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["calc_name"] == "标准方案（新）"
    assert body["note"] == "调整"
    assert body["revision_no"] == 2
    assert body["override_count"] == 0

    revisions = client.get(
        revisions_url(scheme["id"]), headers=superuser_token_headers
    ).json()
    assert [item["version_no"] for item in revisions["data"]] == [2, 1]
    assert revisions["data"][0]["change_note"] == "更名"
    assert revisions["data"][0]["snapshot"]["calc_name"] == "标准方案（新）"

    stale = client.patch(
        scheme_url(scheme["id"]),
        headers=superuser_token_headers,
        json={"calc_name": "过期", "base_revision_no": 1},
    )
    assert stale.status_code == 409, stale.text
    assert error_detail(stale)["code"] == "config_revision_conflict"

    no_change = client.patch(
        scheme_url(scheme["id"]),
        headers=superuser_token_headers,
        json={"base_revision_no": 2},
    )
    assert no_change.status_code == 200, no_change.text
    assert no_change.json()["revision_no"] == 2

    for field, value in (
        ("calc_code", "OTHER"),
        ("company_id", str(uuid.uuid7())),
        ("id", str(uuid.uuid7())),
    ):
        immutable = client.patch(
            scheme_url(scheme["id"]),
            headers=superuser_token_headers,
            json={"base_revision_no": 2, field: value},
        )
        assert immutable.status_code == 422, (field, immutable.text)
        assert immutable.json()["detail"][0]["msg"] == "该字段不可修改"

    unknown = client.patch(
        scheme_url(uuid.uuid7()),
        headers=superuser_token_headers,
        json={"calc_name": "不存在", "base_revision_no": 0},
    )
    assert unknown.status_code == 404


def test_formulas_get_returns_effective_defaults_dependencies_and_warnings(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    company = create_company(db)
    scheme = create_scheme(client, superuser_token_headers, company.id)

    response = client.get(formulas_url(scheme["id"]), headers=superuser_token_headers)

    assert response.status_code == 200, response.text
    body = response.json()
    assert body["scheme_id"] == scheme["id"]
    assert body["revision_no"] == 1
    assert body["engine_version"] == "1.0.0"
    assert body["valid"] is True
    assert body["formula_errors"] == []
    assert body["warnings"] == []
    assert body["overrides"] == []

    fields = {item["field_key"]: item for item in body["effective_formulas"]}
    assert len(fields) == 10
    assert fields["base_pay"]["source"] == "default"
    assert fields["base_pay"]["normalized_formula"].startswith("ROUND(")
    assert fields["base_pay"]["dependencies"] == [
        "base_salary",
        "weekday_full",
        "weekday_attended",
    ]
    assert fields["net"]["dependencies"] == ["gross", "deduct_sum"]
    order = body["topological_order"]
    assert order.index("base_pay") < order.index("performance")
    assert order.index("gross") < order.index("net")
    assert re.fullmatch(r"[0-9a-f]{64}", body["formula_hash"])


def test_put_replaces_the_full_override_set_and_omission_deletes(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    company = create_company(db)
    scheme = create_scheme(client, superuser_token_headers, company.id)

    response = client.put(
        formulas_url(scheme["id"]),
        headers=superuser_token_headers,
        json={
            "formulas": [
                {"field_key": "base_pay", "formula": "ROUND(base_salary, 2)"},
                {
                    "field_key": "net",
                    "formula": "=gross + 100",
                    "note": "固定加项",
                },
            ],
            "base_revision_no": 1,
            "change_note": "首次覆盖",
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["revision_no"] == 2
    assert [(item["field_key"], item["formula"]) for item in body["overrides"]] == [
        ("base_pay", "ROUND(base_salary, 2)"),
        ("net", "gross + 100"),
    ]
    fields = {item["field_key"]: item for item in body["effective_formulas"]}
    assert fields["base_pay"]["source"] == "override"
    assert fields["base_pay"]["normalized_formula"] == "ROUND(base_salary, 2)"
    assert fields["net"]["source"] == "override"
    assert fields["net"]["normalized_formula"] == "gross + 100"
    assert fields["gross"]["source"] == "default"

    omitted = client.put(
        formulas_url(scheme["id"]),
        headers=superuser_token_headers,
        json={
            "formulas": [{"field_key": "base_pay", "formula": "base_salary"}],
            "base_revision_no": 2,
        },
    )
    assert omitted.status_code == 200, omitted.text
    omitted_body = omitted.json()
    assert [item["field_key"] for item in omitted_body["overrides"]] == ["base_pay"]
    omitted_fields = {
        item["field_key"]: item for item in omitted_body["effective_formulas"]
    }
    assert omitted_fields["net"]["source"] == "default"
    assert omitted_fields["net"]["normalized_formula"] == "ROUND(gross + deduct_sum, 2)"
    assert (
        db.exec(
            select(CalcSchemeFormula).where(
                CalcSchemeFormula.calc_scheme_id == uuid.UUID(scheme["id"])
            )
        ).all()
        != []
    )

    cleared = client.put(
        formulas_url(scheme["id"]),
        headers=superuser_token_headers,
        json={"formulas": [], "base_revision_no": 3},
    )
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["overrides"] == []
    assert cleared.json()["revision_no"] == 4


def test_put_rejects_non_formula_unknown_and_invalid_formulas(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    company = create_company(db)
    scheme = create_scheme(client, superuser_token_headers, company.id)

    cases = [
        (
            [{"field_key": "phone_allowance", "formula": "1"}],
            "formula_type_error",
        ),
        ([{"field_key": "not_a_field", "formula": "1"}], "formula_unknown_field"),
        ([{"field_key": "net", "formula": "gross +"}], "formula_syntax_error"),
        (
            [
                {"field_key": "base_pay", "formula": "performance + 1"},
                {"field_key": "performance", "formula": "base_pay + 1"},
            ],
            "formula_cycle",
        ),
    ]
    for formulas, code in cases:
        response = client.put(
            formulas_url(scheme["id"]),
            headers=superuser_token_headers,
            json={"formulas": formulas, "base_revision_no": 1},
        )
        assert response.status_code == 409, (formulas, response.text)
        detail = error_detail(response)
        assert detail["code"] == "formula_invalid"
        assert detail["formula_errors"], formulas
        if code is not None:
            assert detail["formula_errors"][0]["code"] == code, detail
        assert detail["formula_errors"][0]["field_key"] is not None

    assert (
        db.exec(
            select(CalcSchemeFormula).where(
                CalcSchemeFormula.calc_scheme_id == uuid.UUID(scheme["id"])
            )
        ).all()
        == []
    )
    fetched = client.get(
        scheme_url(scheme["id"]), headers=superuser_token_headers
    ).json()
    assert fetched["revision_no"] == 1

    duplicate = client.put(
        formulas_url(scheme["id"]),
        headers=superuser_token_headers,
        json={
            "formulas": [
                {"field_key": "net", "formula": "gross"},
                {"field_key": "net", "formula": "deduct_sum"},
            ],
            "base_revision_no": 1,
        },
    )
    assert duplicate.status_code == 422, duplicate.text

    missing_list = client.put(
        formulas_url(scheme["id"]),
        headers=superuser_token_headers,
        json={"base_revision_no": 1},
    )
    assert missing_list.status_code == 422, missing_list.text


def test_put_revision_records_normalized_formulas_hash_and_engine_version(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    company = create_company(db)
    scheme = create_scheme(client, superuser_token_headers, company.id)
    response = client.put(
        formulas_url(scheme["id"]),
        headers=superuser_token_headers,
        json={
            "formulas": [
                {
                    "field_key": "net",
                    "formula": "=ROUND(gross + 100, 2)",
                    "note": "加一百",
                }
            ],
            "base_revision_no": 1,
            "change_note": "覆盖实发",
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()

    revisions = client.get(
        revisions_url(scheme["id"]), headers=superuser_token_headers
    ).json()
    assert [item["version_no"] for item in revisions["data"]] == [2, 1]
    snapshot = revisions["data"][0]["snapshot"]
    assert snapshot["calc_code"] == "STD"
    assert snapshot["engine_version"] == "1.0.0"
    assert snapshot["formula_hash"] == body["formula_hash"]
    assert snapshot["overrides"] == [
        {
            "field_key": "net",
            "source_formula": "=ROUND(gross + 100, 2)",
            "normalized_formula": "ROUND(gross + 100, 2)",
            "note": "加一百",
        }
    ]
    stored = db.exec(select(CalcSchemeFormula)).one()
    assert stored.formula_expr == "=ROUND(gross + 100, 2)"
    assert snapshot["effective_formulas"]["net"] == "ROUND(gross + 100, 2)"
    assert snapshot["effective_formulas"]["gross"] == "ROUND(normal_pay + addon_sum, 2)"
    assert snapshot["default_formulas"]["gross"] == "ROUND(normal_pay + addon_sum, 2)"
    assert revisions["data"][0]["change_note"] == "覆盖实发"

    revision_id = revisions["data"][0]["id"]
    detail = client.get(
        revision_url(scheme["id"], revision_id),
        headers=superuser_token_headers,
    )
    assert detail.status_code == 200, detail.text
    assert detail.json()["snapshot"]["formula_hash"] == body["formula_hash"]


def test_deactivation_is_blocked_while_a_position_assembly_references_the_scheme(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    company = create_company(db)
    department = create_department(db, company=company)
    position = create_position(db, company=company, dept=department)
    create_employee(db, dept=department, position=position)
    scheme = create_scheme(client, superuser_token_headers, company.id)
    composition = CompensationComposition(
        company_id=company.id, comp_code="STD", comp_name="标准薪资构成"
    )
    db.add(composition)
    db.commit()
    db.refresh(composition)
    workday = create_workday_param(db, company=company)
    create_position_assembly(
        db,
        position=position,
        comp_id=composition.id,
        calc_scheme_id=uuid.UUID(scheme["id"]),
        workday_param_id=workday.id,
    )

    blocked = client.patch(
        scheme_url(scheme["id"]),
        headers=superuser_token_headers,
        json={"is_active": False, "base_revision_no": 1},
    )
    assert blocked.status_code == 409, blocked.text
    detail = error_detail(blocked)
    assert detail["code"] == "deactivate_blocked"
    assert detail["blocker_count"] == 1
    assert detail["blockers"][0]["type"] == "position"
    assert detail["blockers"][0]["code"] == position.position_code

    fetched = client.get(
        scheme_url(scheme["id"]), headers=superuser_token_headers
    ).json()
    assert fetched["position_count"] == 1


def test_referenced_schemes_cannot_be_deactivated_but_unreferenced_ones_can(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    company = create_company(db)
    scheme = create_scheme(client, superuser_token_headers, company.id)

    deactivated = client.patch(
        scheme_url(scheme["id"]),
        headers=superuser_token_headers,
        json={"is_active": False, "base_revision_no": 1},
    )
    assert deactivated.status_code == 200, deactivated.text
    assert deactivated.json()["is_active"] is False

    reactivated = client.patch(
        scheme_url(scheme["id"]),
        headers=superuser_token_headers,
        json={"is_active": True, "base_revision_no": 2},
    )
    assert reactivated.status_code == 200, reactivated.text
    assert reactivated.json()["is_active"] is True


def test_reactivation_is_rejected_when_an_override_references_an_inactive_field(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    company = create_company(db)
    scheme = create_scheme(client, superuser_token_headers, company.id, is_active=False)
    field = SalaryFieldDef(
        field_key="special_bonus",
        label="特别奖",
        category="addon",
        calc_mode=SalaryFieldCalcMode.FORMULA,
        default_formula="ROUND(base_salary, 2)",
        display_order=1_000,
    )
    db.add(field)
    db.commit()
    db.refresh(field)

    replaced = client.put(
        formulas_url(scheme["id"]),
        headers=superuser_token_headers,
        json={
            "formulas": [
                {"field_key": "special_bonus", "formula": "ROUND(base_salary, 2)"}
            ],
            "base_revision_no": 1,
        },
    )
    assert replaced.status_code == 200, replaced.text

    field.is_active = False
    db.add(field)
    db.commit()

    blocked = client.patch(
        scheme_url(scheme["id"]),
        headers=superuser_token_headers,
        json={"is_active": True, "base_revision_no": 2},
    )
    assert blocked.status_code == 409, blocked.text
    detail = error_detail(blocked)
    assert detail["code"] == "formula_invalid"
    assert detail["formula_errors"][0]["code"] == "formula_inactive_field"
    assert detail["formula_errors"][0]["field_key"] == "special_bonus"

    fetched = client.get(
        scheme_url(scheme["id"]), headers=superuser_token_headers
    ).json()
    assert fetched["is_active"] is False


def test_values_affecting_scheme_changes_mark_current_months_stale(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    company = create_company(db)
    department = create_department(db, company=company)
    position = create_position(db, company=company, dept=department)
    create_employee(db, dept=department, position=position)
    scheme = create_scheme(client, superuser_token_headers, company.id)
    composition = CompensationComposition(
        company_id=company.id, comp_code="STD", comp_name="标准薪资构成"
    )
    db.add(composition)
    db.commit()
    db.refresh(composition)
    workday = create_workday_param(db, company=company)
    create_position_assembly(
        db,
        position=position,
        comp_id=composition.id,
        calc_scheme_id=uuid.UUID(scheme["id"]),
        workday_param_id=workday.id,
    )
    month = create_payroll_month(
        db,
        company=company,
        month=current_payroll_month(),
        status=PayrollMonthStatus.CALCULATED,
    )

    display_only = client.patch(
        scheme_url(scheme["id"]),
        headers=superuser_token_headers,
        json={"calc_name": "标准方案（显示）", "base_revision_no": 1},
    )
    assert display_only.status_code == 200, display_only.text
    db.refresh(month)
    assert month.config_stale is False

    formula_change = client.put(
        formulas_url(scheme["id"]),
        headers=superuser_token_headers,
        json={
            "formulas": [{"field_key": "net", "formula": "gross + 100"}],
            "base_revision_no": 2,
        },
    )
    assert formula_change.status_code == 200, formula_change.text
    db.refresh(month)
    assert month.config_stale is True
    assert month.config_stale_detail is not None
    assert month.config_stale_detail["entity_type"] == "calc_scheme"
    assert month.config_stale_detail["entity_id"] == scheme["id"]

    month.config_stale = False
    month.config_stale_detail = None
    db.add(month)
    db.commit()
    same_formulas = client.put(
        formulas_url(scheme["id"]),
        headers=superuser_token_headers,
        json={
            "formulas": [{"field_key": "net", "formula": "gross + 100"}],
            "base_revision_no": 3,
        },
    )
    assert same_formulas.status_code == 200, same_formulas.text
    db.refresh(month)
    assert month.config_stale is False


def test_scheme_overrides_apply_to_the_trial_calculation(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    company = create_company(db)
    scheme = create_scheme(client, superuser_token_headers, company.id)
    client.put(
        formulas_url(scheme["id"]),
        headers=superuser_token_headers,
        json={
            "formulas": [{"field_key": "net", "formula": "gross + 100"}],
            "base_revision_no": 1,
        },
    )

    response = client.post(
        f"{FORMULAS}/trial",
        headers=superuser_token_headers,
        json={
            "company_id": str(company.id),
            "month": "2026-11",
            "calc_scheme_id": scheme["id"],
        },
    )

    assert response.status_code == 200, response.text
    fields = {item["field_key"]: item for item in response.json()["fields"]}
    assert fields["net"]["value"] == "6600.00"
    assert fields["net"]["formula"] == "gross + 100"


def test_revisions_are_scoped_and_there_is_no_hard_delete(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    company = create_company(db)
    first = create_scheme(client, superuser_token_headers, company.id)
    second = create_scheme(client, superuser_token_headers, company.id, calc_code="ALT")
    client.patch(
        scheme_url(first["id"]),
        headers=superuser_token_headers,
        json={"calc_name": "第一次", "base_revision_no": 1},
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

    deleted = client.delete(scheme_url(first["id"]), headers=superuser_token_headers)
    assert deleted.status_code == 405, deleted.text
    assert (
        db.exec(
            select(PayrollConfigRevision).where(
                PayrollConfigRevision.entity_id == uuid.UUID(first["id"])
            )
        ).all()
        != []
    )


def test_payroll_responses_are_not_cacheable(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    company = create_company(db)
    scheme = create_scheme(client, superuser_token_headers, company.id)

    response = client.get(formulas_url(scheme["id"]), headers=superuser_token_headers)

    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"


def test_creating_a_scheme_uses_the_seeded_formula_defaults(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    company = create_company(db)
    created = create_scheme(
        client, superuser_token_headers, company.id, calc_code="NEW"
    )
    formulas = client.get(
        formulas_url(created["id"]), headers=superuser_token_headers
    ).json()
    assert formulas["valid"] is True
    assert len(formulas["effective_formulas"]) == 10
    assert (
        db.exec(
            select(PayrollConfigRevision).where(
                PayrollConfigRevision.entity_id == uuid.UUID(created["id"])
            )
        ).all()
        != []
    )
