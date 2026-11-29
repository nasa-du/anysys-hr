"""Payroll month lifecycle HTTP contract and service semantics.

Seam: ``/api/v1/payroll/months`` plus the run, snapshot, and event history
routes (spec 8 and 12.3.10). The tests cover the synthetic draft, lazy row
creation, checklist gates, calculation failure retention, the confirm/pay/
unlock state machine, empty-draft deletion, full recalculation, paid snapshot
self-containment, and company isolation.
"""

import uuid
from datetime import date
from decimal import Decimal
from typing import Any

from fastapi.testclient import TestClient
from sqlmodel import Session, col, select

from app.core.config import settings
from app.enums import (
    AttendanceMonthStatus,
    PayrollCalcRunTrigger,
    PayrollMonthEventType,
    PayrollMonthStatus,
)
from app.models import (
    AttendanceMonth,
    AttendanceMonthSummary,
    PayrollCalcRun,
    PayrollMonth,
    PayrollMonthEvent,
    PayrollResult,
)
from app.services.payroll import config_staleness, month_state
from app.services.payroll.common import current_payroll_month
from tests.payroll.calc_fixtures import (
    ATTENDANCE_VALUES,
    add_monthly_inputs,
    create_config_bundle,
    create_scope_employee,
    lock_attendance,
)
from tests.utils.attendance_factories import create_attendance_month_summary
from tests.utils.factories import create_company
from tests.utils.payroll_factories import create_payroll_month

MONTH = "2026-09"
MONTH_DATE = date(2026, 9, 1)
API = f"{settings.API_V1_STR}/payroll"
ATTENDANCE_API = f"{settings.API_V1_STR}/attendance/months"


def _url(path: str) -> str:
    return f"{API}{path}"


def _month_label(value: date) -> str:
    return value.strftime("%Y-%m")


def _shift_month(value: date, offset: int) -> date:
    index = value.year * 12 + value.month - 1 + offset
    return date(index // 12, index % 12 + 1, 1)


def _detail(response: Any) -> dict[str, Any]:
    return response.json()["detail"]


def _setup(
    db: Session,
    *,
    month: date = MONTH_DATE,
    inputs: bool = True,
    attendance: bool = True,
    employee_no: str = "E0001",
) -> tuple[Any, list[Any]]:
    bundle = create_config_bundle(db)
    person = create_scope_employee(
        db,
        bundle,
        employee_no=employee_no,
        employee_name="张三",
        hire_date=date(2025, 1, 1),
    )
    if inputs:
        add_monthly_inputs(
            db,
            company_id=bundle.company.id,
            month=month,
            employees=[person],
        )
    if attendance:
        lock_attendance(db, company=bundle.company, month=month, employees=[person])
    return bundle, [person]


def _calculate(
    client: TestClient,
    headers: dict[str, str],
    *,
    company_id: uuid.UUID,
    month: str = MONTH,
    refresh_attendance: bool = False,
) -> Any:
    return client.post(
        _url(f"/months/{month}/calculate"),
        headers=headers,
        params={
            "company_id": str(company_id),
            "refresh_attendance": refresh_attendance,
        },
    )


def _get_month(
    client: TestClient,
    headers: dict[str, str],
    *,
    company_id: uuid.UUID,
    month: str = MONTH,
) -> Any:
    return client.get(
        _url(f"/months/{month}"),
        headers=headers,
        params={"company_id": str(company_id)},
    )


def _checklist(
    client: TestClient,
    headers: dict[str, str],
    *,
    company_id: uuid.UUID,
    month: str = MONTH,
) -> Any:
    return client.get(
        _url(f"/months/{month}/checklist"),
        headers=headers,
        params={"company_id": str(company_id)},
    )


def _check(body: dict[str, Any], code: str) -> dict[str, Any]:
    return next(item for item in body["checks"] if item["code"] == code)


def _action(
    client: TestClient,
    headers: dict[str, str],
    action: str,
    *,
    company_id: uuid.UUID,
    month: str = MONTH,
    body: dict[str, Any] | None = None,
) -> Any:
    return client.post(
        _url(f"/months/{month}/{action}"),
        headers=headers,
        params={"company_id": str(company_id)},
        json=body,
    )


def _runs(
    client: TestClient,
    headers: dict[str, str],
    *,
    company_id: uuid.UUID,
    month: str = MONTH,
) -> Any:
    return client.get(
        _url(f"/months/{month}/calc-runs/"),
        headers=headers,
        params={"company_id": str(company_id)},
    )


def _count(db: Session, model: Any) -> int:
    return len(db.exec(select(model)).all())


def _attendance_post(
    client: TestClient,
    headers: dict[str, str],
    action: str,
    *,
    company_id: uuid.UUID,
    body: dict[str, Any] | None = None,
    month: str = MONTH,
) -> Any:
    kwargs = {"json": body} if body is not None else {}
    return client.post(
        f"{ATTENDANCE_API}/{month}/{action}",
        headers=headers,
        params={"company_id": str(company_id)},
        **kwargs,
    )


def _unlock_attendance(
    client: TestClient,
    headers: dict[str, str],
    company_id: uuid.UUID,
    *,
    month: str = MONTH,
) -> None:
    response = _attendance_post(
        client,
        headers,
        "unlock",
        company_id=company_id,
        body={"reason": "测试解锁考勤"},
        month=month,
    )
    assert response.status_code == 200, response.text


def _relock_attendance(
    client: TestClient,
    headers: dict[str, str],
    db: Session,
    *,
    company_id: uuid.UUID,
    employees: list[Any],
) -> None:
    """Recalculate, confirm, and lock after an unlock.

    The payroll fixtures create attendance summaries without roster or punch
    data, so a real recalculation produces an empty run. Recreate the
    summaries against that run so the locked month still covers the scope.
    """
    calculated = _attendance_post(client, headers, "calculate", company_id=company_id)
    assert calculated.status_code == 200, calculated.text
    run = calculated.json()
    attendance_month_id = uuid.UUID(run["attendance_month_id"])
    calc_run_id = uuid.UUID(run["id"])
    db.expire_all()
    for row in db.exec(
        select(AttendanceMonthSummary).where(
            col(AttendanceMonthSummary.attendance_month_id) == attendance_month_id
        )
    ).all():
        db.delete(row)
    db.commit()
    values = {key: Decimal(value) for key, value in ATTENDANCE_VALUES.items()}
    for employee in employees:
        create_attendance_month_summary(
            db,
            company_id=company_id,
            attendance_month_id=attendance_month_id,
            calc_run_id=calc_run_id,
            employee_id=employee.id,
            **values,
        )
    for action in ("confirm", "lock"):
        response = _attendance_post(client, headers, action, company_id=company_id)
        assert response.status_code == 200, (action, response.text)


def _put_manual_input(
    client: TestClient,
    headers: dict[str, str],
    *,
    company_id: uuid.UUID,
    employee_id: uuid.UUID,
    value: str = "123.00",
    month: str = MONTH,
) -> Any:
    return client.put(
        _url(f"/months/{month}/inputs/{employee_id}"),
        headers=headers,
        params={"company_id": str(company_id)},
        json={"values": [{"field_key": "phone_allowance", "value": value}]},
    )


def _commit_payroll_import(
    client: TestClient,
    headers: dict[str, str],
    *,
    company_id: uuid.UUID,
    employee_no: str,
) -> Any:
    preview = client.post(
        _url("/imports/preview"),
        headers=headers,
        data={
            "company_id": str(company_id),
            "month": MONTH,
            "text": f"工号,话费\n{employee_no},100.00",
        },
    )
    assert preview.status_code == 200, preview.text
    batch_id = preview.json()["batch"]["id"]
    commit = client.post(_url(f"/imports/{batch_id}/commit"), headers=headers)
    assert commit.status_code == 200, commit.text
    return commit


def test_all_month_endpoints_require_login(client: TestClient) -> None:
    company_id = uuid.uuid4()
    month = "2026-09"
    paths: list[tuple[str, str, dict[str, Any] | None]] = [
        ("get", f"/months/?company_id={company_id}", None),
        ("get", f"/months/{month}?company_id={company_id}", None),
        ("get", f"/months/{month}/checklist?company_id={company_id}", None),
        ("post", f"/months/{month}/calculate?company_id={company_id}", None),
        ("post", f"/months/{month}/confirm?company_id={company_id}", None),
        ("post", f"/months/{month}/unconfirm?company_id={company_id}", None),
        ("post", f"/months/{month}/pay?company_id={company_id}", None),
        (
            "post",
            f"/months/{month}/unlock?company_id={company_id}",
            {"reason": "test"},
        ),
        ("delete", f"/months/{month}?company_id={company_id}", None),
        ("post", "/months/recalculate-all", {"company_id": str(company_id)}),
        ("get", f"/months/{month}/calc-runs/?company_id={company_id}", None),
        ("get", f"/calc-runs/{uuid.uuid4()}?company_id={company_id}", None),
        ("get", f"/months/{month}/snapshots/?company_id={company_id}", None),
        ("get", f"/snapshots/{uuid.uuid4()}?company_id={company_id}", None),
        ("get", f"/months/{month}/events/?company_id={company_id}", None),
    ]
    for method, path, body in paths:
        kwargs = {"json": body} if method == "post" else {}
        response = getattr(client, method)(_url(path), **kwargs)
        assert response.status_code == 401, (method, path, response.text)


def test_get_month_returns_synthetic_draft_without_writing(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    company = create_company(db)
    response = _get_month(client, superuser_token_headers, company_id=company.id)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["exists"] is False
    assert body["status"] == "draft"
    assert body["input_version"] == 0
    assert body["latest_calc_run"] is None
    assert body["latest_success_run"] is None
    assert body["latest_snapshot"] is None
    assert body["attendance_status"] == "not_calculated"
    assert body["attendance_month_state"] == "missing"
    assert body["needs_recalc"] is False
    assert _count(db, PayrollMonth) == 0

    listing = client.get(
        _url("/months/"),
        headers=superuser_token_headers,
        params={"company_id": str(company.id)},
    )
    assert listing.status_code == 200, listing.text
    assert listing.json() == {"data": [], "count": 0}
    assert _count(db, PayrollMonth) == 0


def test_calculate_creates_a_month_lazily_with_initial_trigger(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    bundle, _people = _setup(db, inputs=False, attendance=True)
    assert _count(db, PayrollMonth) == 0

    response = _calculate(client, superuser_token_headers, company_id=bundle.company.id)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["trigger"] == "initial"
    assert body["status"] == "succeeded"
    assert body["summary"]["employee_count"] == 1
    assert body["month"] == MONTH
    assert _count(db, PayrollMonth) == 1

    month = _get_month(
        client, superuser_token_headers, company_id=bundle.company.id
    ).json()
    assert month["exists"] is True
    assert month["status"] == "calculated"
    assert month["latest_success_run"]["id"] == body["id"]
    assert month["attendance_status"] == "fresh"

    refreshed = _calculate(
        client,
        superuser_token_headers,
        company_id=bundle.company.id,
        refresh_attendance=True,
    )
    assert refreshed.status_code == 200, refreshed.text
    assert refreshed.json()["trigger"] == "attendance_refresh"


def test_checklist_uses_the_historical_snapshot_configuration(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    bundle, _people = _setup(db)
    assert (
        _calculate(
            client, superuser_token_headers, company_id=bundle.company.id
        ).status_code
        == 200
    )

    # A later configuration edit must not block a historical recalculation;
    # the checklist and runner both use the last successful snapshot.
    bundle.composition.is_active = False
    db.add(bundle.composition)
    db.commit()

    checklist = _checklist(
        client, superuser_token_headers, company_id=bundle.company.id
    ).json()
    assert checklist["can_calculate"] is True
    assert _check(checklist, "config_active")["status"] == "pass"
    assert _check(checklist, "position_configured")["status"] == "pass"
    assert _check(checklist, "config_stale")["status"] == "pass"

    recalculated = _calculate(
        client, superuser_token_headers, company_id=bundle.company.id
    )
    assert recalculated.status_code == 200, recalculated.text


def test_concurrent_calculation_returns_calc_in_progress(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    bundle, _people = _setup(db)

    with month_state.calculation_lock(db, bundle.company.id, MONTH_DATE):
        response = _calculate(
            client, superuser_token_headers, company_id=bundle.company.id
        )

    assert response.status_code == 409, response.text
    assert _detail(response)["code"] == "calc_in_progress"


def test_manual_input_and_import_commit_share_the_month_lock(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    bundle, people = _setup(db)
    preview = client.post(
        _url("/imports/preview"),
        headers=superuser_token_headers,
        data={
            "company_id": str(bundle.company.id),
            "month": MONTH,
            "text": f"工号,话费\n{people[0].employee_no},100.00",
        },
    )
    assert preview.status_code == 200, preview.text
    batch_id = preview.json()["batch"]["id"]

    with month_state.calculation_lock(db, bundle.company.id, MONTH_DATE):
        manual = _put_manual_input(
            client,
            superuser_token_headers,
            company_id=bundle.company.id,
            employee_id=people[0].id,
        )
        commit = client.post(
            _url(f"/imports/{batch_id}/commit"), headers=superuser_token_headers
        )

    assert manual.status_code == 409
    assert _detail(manual)["code"] == "calc_in_progress"
    assert commit.status_code == 409
    assert _detail(commit)["code"] == "import_commit_conflict"


def test_missing_attendance_blocks_calculate_and_keeps_a_failed_run(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    bundle, _people = _setup(db, inputs=True, attendance=False)

    checklist = _checklist(
        client, superuser_token_headers, company_id=bundle.company.id
    ).json()
    assert checklist["can_calculate"] is False
    assert _check(checklist, "attendance_locked")["status"] == "block"
    assert _check(checklist, "employees_in_scope")["status"] == "pass"
    assert _check(checklist, "position_configured")["status"] == "pass"

    response = _calculate(client, superuser_token_headers, company_id=bundle.company.id)
    assert response.status_code == 409, response.text
    detail = _detail(response)
    assert detail["code"] == "attendance_month_missing"
    run_id = detail["calc_run_id"]
    assert run_id is not None

    month = _get_month(
        client, superuser_token_headers, company_id=bundle.company.id
    ).json()
    assert month["exists"] is True
    assert month["status"] == "draft"
    assert month["latest_run_failed"] is True
    assert month["latest_calc_run"]["status"] == "failed"
    assert month["latest_calc_run"]["error_code"] == "attendance_month_missing"
    assert month["latest_success_run"] is None
    assert _count(db, PayrollResult) == 0

    runs = _runs(client, superuser_token_headers, company_id=bundle.company.id).json()
    assert runs["count"] == 1
    assert runs["data"][0]["id"] == run_id
    assert runs["data"][0]["status"] == "failed"
    assert runs["data"][0]["summary"]["error_code"] == "attendance_month_missing"

    run_detail = client.get(
        _url(f"/calc-runs/{run_id}"),
        headers=superuser_token_headers,
        params={"company_id": str(bundle.company.id)},
    )
    assert run_detail.status_code == 200, run_detail.text
    assert run_detail.json()["summary"]["error_code"] == "attendance_month_missing"

    # An empty draft with only a failed run is still deletable.
    deleted = client.delete(
        _url(f"/months/{MONTH}"),
        headers=superuser_token_headers,
        params={"company_id": str(bundle.company.id)},
    )
    assert deleted.status_code == 200, deleted.text
    assert _count(db, PayrollMonth) == 0
    assert _count(db, PayrollCalcRun) == 0


def test_confirm_pay_unlock_state_machine_and_snapshots(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    bundle, people = _setup(db)

    checklist = _checklist(
        client, superuser_token_headers, company_id=bundle.company.id
    ).json()
    assert checklist["can_calculate"] is True
    assert checklist["can_confirm"] is False
    assert checklist["can_pay"] is False
    assert all(
        item["status"] != "block"
        for item in checklist["checks"]
        if item["code"] in {"attendance_locked", "employees_in_scope"}
    )

    calculated = _calculate(
        client, superuser_token_headers, company_id=bundle.company.id
    )
    assert calculated.status_code == 200, calculated.text
    run = calculated.json()
    assert run["status"] == "succeeded"
    assert run["summary"]["totals"]["net"] == "14628.16"
    assert run["summary"]["negative_net_count"] == 0

    month = _get_month(
        client, superuser_token_headers, company_id=bundle.company.id
    ).json()
    assert month["status"] == "calculated"
    assert month["input_stale"] is False
    assert month["scope_stale"] is False
    assert month["needs_recalc"] is False
    assert month["latest_success_run"]["id"] == run["id"]

    assert (
        _action(
            client, superuser_token_headers, "unconfirm", company_id=bundle.company.id
        ).status_code
        == 409
    )
    assert (
        _action(
            client, superuser_token_headers, "pay", company_id=bundle.company.id
        ).status_code
        == 409
    )

    confirmed = _action(
        client, superuser_token_headers, "confirm", company_id=bundle.company.id
    )
    assert confirmed.status_code == 200, confirmed.text
    assert confirmed.json()["status"] == "confirmed"
    assert confirmed.json()["confirmed_at"] is not None

    confirmed_calc = _calculate(
        client, superuser_token_headers, company_id=bundle.company.id
    )
    assert confirmed_calc.status_code == 409
    assert _detail(confirmed_calc)["code"] == "month_confirmed"

    unconfirmed = _action(
        client, superuser_token_headers, "unconfirm", company_id=bundle.company.id
    )
    assert unconfirmed.status_code == 200, unconfirmed.text
    assert unconfirmed.json()["status"] == "calculated"
    assert unconfirmed.json()["confirmed_at"] is None

    assert (
        _action(
            client, superuser_token_headers, "confirm", company_id=bundle.company.id
        ).status_code
        == 200
    )
    paid = _action(client, superuser_token_headers, "pay", company_id=bundle.company.id)
    assert paid.status_code == 200, paid.text
    paid_body = paid.json()
    assert paid_body["status"] == "paid"
    assert paid_body["paid_at"] is not None
    assert paid_body["latest_snapshot"]["version"] == 1
    assert paid_body["latest_snapshot"]["headcount"] == 1
    assert paid_body["latest_snapshot"]["totals"]["net"] == "14628.16"

    # Paid months reject recalculation and deletion.
    blocked = _calculate(client, superuser_token_headers, company_id=bundle.company.id)
    assert blocked.status_code == 409
    assert _detail(blocked)["code"] == "month_paid"
    blocked_delete = client.delete(
        _url(f"/months/{MONTH}"),
        headers=superuser_token_headers,
        params={"company_id": str(bundle.company.id)},
    )
    assert blocked_delete.status_code == 409
    assert _detail(blocked_delete)["code"] == "month_not_empty"

    snapshots = client.get(
        _url(f"/months/{MONTH}/snapshots/"),
        headers=superuser_token_headers,
        params={"company_id": str(bundle.company.id)},
    ).json()
    assert snapshots["count"] == 1
    snapshot_id = snapshots["data"][0]["id"]
    snapshot = client.get(
        _url(f"/snapshots/{snapshot_id}"),
        headers=superuser_token_headers,
        params={"company_id": str(bundle.company.id), "include_payload": True},
    )
    assert snapshot.status_code == 200, snapshot.text
    payload = snapshot.json()["payload"]
    assert payload["config_snapshot"]["field_defs"]
    assert payload["input_snapshot"]["employee_ids"] == [str(people[0].id)]
    assert payload["attendance_source"]["attendance_snapshot_id"]
    assert payload["headcount"] == 1
    assert payload["totals"]["net"] == "14628.16"
    employee = payload["results"][0]
    assert employee["employee_no"] == "E0001"
    assert employee["employee_name"] == "张三"
    assert employee["fields"]["net"]["value"] == "14628.16"
    assert employee["totals"]["net"] == "14628.16"

    unlocked = _action(
        client,
        superuser_token_headers,
        "unlock",
        company_id=bundle.company.id,
        body={"reason": "补发调整"},
    )
    assert unlocked.status_code == 200, unlocked.text
    unlocked_body = unlocked.json()
    assert unlocked_body["status"] == "confirmed"
    assert unlocked_body["paid_at"] is None
    assert unlocked_body["unlock_reason"] == "补发调整"
    assert unlocked_body["latest_snapshot"]["version"] == 1

    blank_reason = _action(
        client,
        superuser_token_headers,
        "unlock",
        company_id=bundle.company.id,
        body={"reason": "   "},
    )
    assert blank_reason.status_code == 422

    paid_again = _action(
        client, superuser_token_headers, "pay", company_id=bundle.company.id
    )
    assert paid_again.status_code == 200, paid_again.text
    assert paid_again.json()["latest_snapshot"]["version"] == 2
    assert (
        client.get(
            _url(f"/months/{MONTH}/snapshots/"),
            headers=superuser_token_headers,
            params={"company_id": str(bundle.company.id)},
        ).json()["count"]
        == 2
    )

    events = client.get(
        _url(f"/months/{MONTH}/events/"),
        headers=superuser_token_headers,
        params={"company_id": str(bundle.company.id)},
    ).json()
    event_types = [item["event"] for item in events["data"]]
    assert event_types == [
        "paid",
        "unlocked",
        "paid",
        "confirmed",
        "unconfirmed",
        "confirmed",
    ]
    assert events["data"][1]["reason"] == "补发调整"

    # Paid correction flow: a paid month must be unlocked before unconfirming.
    still_paid = _action(
        client, superuser_token_headers, "unconfirm", company_id=bundle.company.id
    )
    assert still_paid.status_code == 409
    assert _detail(still_paid)["code"] == "month_paid"
    assert (
        _action(
            client,
            superuser_token_headers,
            "unlock",
            company_id=bundle.company.id,
            body={"reason": "再次调整"},
        ).status_code
        == 200
    )
    assert (
        _action(
            client, superuser_token_headers, "unconfirm", company_id=bundle.company.id
        ).status_code
        == 200
    )
    recalculated = _calculate(
        client, superuser_token_headers, company_id=bundle.company.id
    )
    assert recalculated.status_code == 200, recalculated.text
    assert recalculated.json()["trigger"] == "manual"


def test_latest_failed_run_blocks_confirmation_but_keeps_prior_results(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    bundle, people = _setup(db)
    first = _calculate(client, superuser_token_headers, company_id=bundle.company.id)
    assert first.status_code == 200
    result = db.exec(
        select(PayrollResult).where(col(PayrollResult.employee_id) == people[0].id)
    ).one()
    original_run_id = result.calc_run_id

    _unlock_attendance(client, superuser_token_headers, bundle.company.id)

    failed = _calculate(client, superuser_token_headers, company_id=bundle.company.id)
    assert failed.status_code == 409
    assert _detail(failed)["code"] == "attendance_month_not_locked"

    db.expire_all()
    assert db.get(PayrollResult, result.id) is not None
    assert db.get(PayrollResult, result.id).calc_run_id == original_run_id
    month_row = db.exec(
        select(PayrollMonth).where(col(PayrollMonth.company_id) == bundle.company.id)
    ).one()
    assert month_row.status is PayrollMonthStatus.CALCULATED

    blocked = _action(
        client, superuser_token_headers, "confirm", company_id=bundle.company.id
    )
    assert blocked.status_code == 409
    assert _detail(blocked)["code"] == "latest_run_failed"

    checklist = _checklist(
        client, superuser_token_headers, company_id=bundle.company.id
    ).json()
    assert checklist["can_confirm"] is False
    assert _check(checklist, "latest_run_succeeded")["status"] == "block"

    _relock_attendance(
        client,
        superuser_token_headers,
        db,
        company_id=bundle.company.id,
        employees=people,
    )

    recovered = _calculate(
        client, superuser_token_headers, company_id=bundle.company.id
    )
    assert recovered.status_code == 200, recovered.text
    confirmed = _action(
        client, superuser_token_headers, "confirm", company_id=bundle.company.id
    )
    assert confirmed.status_code == 200, confirmed.text


def test_confirmation_gates_block_stale_input_attendance_and_scope(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    bundle, people = _setup(db)
    assert (
        _calculate(
            client, superuser_token_headers, company_id=bundle.company.id
        ).status_code
        == 200
    )

    manual = _put_manual_input(
        client,
        superuser_token_headers,
        company_id=bundle.company.id,
        employee_id=people[0].id,
    )
    assert manual.status_code == 200, manual.text
    stale_input = _action(
        client, superuser_token_headers, "confirm", company_id=bundle.company.id
    )
    assert stale_input.status_code == 409
    assert _detail(stale_input)["code"] == "input_stale"

    assert (
        _calculate(
            client, superuser_token_headers, company_id=bundle.company.id
        ).status_code
        == 200
    )
    assert (
        _action(
            client, superuser_token_headers, "confirm", company_id=bundle.company.id
        ).status_code
        == 200
    )

    _unlock_attendance(client, superuser_token_headers, bundle.company.id)
    stale_attendance = _action(
        client, superuser_token_headers, "pay", company_id=bundle.company.id
    )
    assert stale_attendance.status_code == 409
    assert _detail(stale_attendance)["code"] == "attendance_source_stale"

    _relock_attendance(
        client,
        superuser_token_headers,
        db,
        company_id=bundle.company.id,
        employees=people,
    )
    assert (
        _action(
            client, superuser_token_headers, "unconfirm", company_id=bundle.company.id
        ).status_code
        == 200
    )
    assert (
        _calculate(
            client, superuser_token_headers, company_id=bundle.company.id
        ).status_code
        == 200
    )
    assert (
        _action(
            client, superuser_token_headers, "confirm", company_id=bundle.company.id
        ).status_code
        == 200
    )

    create_scope_employee(
        db,
        bundle,
        employee_no="E0002",
        employee_name="李四",
        hire_date=date(2025, 1, 1),
    )
    stale_scope = _action(
        client, superuser_token_headers, "pay", company_id=bundle.company.id
    )
    assert stale_scope.status_code == 409
    assert _detail(stale_scope)["code"] == "scope_stale"


def test_config_staleness_warns_without_blocking(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    current = current_payroll_month()
    bundle, _people = _setup(db, month=current)
    month_label = _month_label(current)
    assert (
        _calculate(
            client,
            superuser_token_headers,
            company_id=bundle.company.id,
            month=month_label,
        ).status_code
        == 200
    )

    marked = config_staleness.mark_global_param_months_stale(
        db, global_param_id=uuid.uuid4()
    )
    db.commit()
    assert marked == 1

    checklist = _checklist(
        client,
        superuser_token_headers,
        company_id=bundle.company.id,
        month=month_label,
    ).json()
    assert checklist["can_confirm"] is True
    config_check = _check(checklist, "config_stale")
    assert config_check["status"] == "warn"
    assert any(item["code"] == "config_stale" for item in checklist["warnings"])

    confirmed = _action(
        client,
        superuser_token_headers,
        "confirm",
        company_id=bundle.company.id,
        month=month_label,
    )
    assert confirmed.status_code == 200, confirmed.text


def test_empty_draft_delete_rejects_committed_batches_and_non_drafts(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    bundle, _people = _setup(db)
    assert (
        _calculate(
            client, superuser_token_headers, company_id=bundle.company.id
        ).status_code
        == 200
    )
    blocked = client.delete(
        _url(f"/months/{MONTH}"),
        headers=superuser_token_headers,
        params={"company_id": str(bundle.company.id)},
    )
    assert blocked.status_code == 409
    assert _detail(blocked)["code"] == "month_not_empty"

    # A committed import batch blocks deletion of an otherwise empty draft.
    other, people = _setup(db, inputs=False, attendance=False, employee_no="E0002")
    _commit_payroll_import(
        client,
        superuser_token_headers,
        company_id=other.company.id,
        employee_no=people[0].employee_no,
    )
    month_row = db.exec(
        select(PayrollMonth).where(col(PayrollMonth.company_id) == other.company.id)
    ).one()
    assert month_row.status is PayrollMonthStatus.DRAFT
    blocked_batch = client.delete(
        _url(f"/months/{MONTH}"),
        headers=superuser_token_headers,
        params={"company_id": str(other.company.id)},
    )
    assert blocked_batch.status_code == 409
    assert _detail(blocked_batch)["code"] == "month_not_empty"


def test_recalculate_all_reports_per_month_outcomes(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    current = current_payroll_month()
    bundle, people = _setup(db, month=current)
    person = people[0]
    months = [_shift_month(current, offset) for offset in range(5)]

    # M1 is calculated with stale input and must be recalculated.
    first_label = _month_label(months[0])
    assert (
        _calculate(
            client,
            superuser_token_headers,
            company_id=bundle.company.id,
            month=first_label,
        ).status_code
        == 200
    )
    first_month = db.exec(
        select(PayrollMonth).where(
            col(PayrollMonth.company_id) == bundle.company.id,
            col(PayrollMonth.month) == months[0],
        )
    ).one()
    manual = _put_manual_input(
        client,
        superuser_token_headers,
        company_id=bundle.company.id,
        employee_id=person.id,
        month=first_label,
    )
    assert manual.status_code == 200, manual.text

    # M2 is a draft without attendance: it fails without aborting the rest.
    add_monthly_inputs(
        db, company_id=bundle.company.id, month=months[1], employees=[person]
    )
    failed_label = _month_label(months[1])

    # M3 is confirmed and M4 is paid; both are skipped.
    for index, action in ((2, "confirm"), (3, "pay")):
        month = months[index]
        add_monthly_inputs(
            db, company_id=bundle.company.id, month=month, employees=[person]
        )
        lock_attendance(db, company=bundle.company, month=month, employees=[person])
        label = _month_label(month)
        assert (
            _calculate(
                client,
                superuser_token_headers,
                company_id=bundle.company.id,
                month=label,
            ).status_code
            == 200
        )
        assert (
            _action(
                client,
                superuser_token_headers,
                "confirm",
                company_id=bundle.company.id,
                month=label,
            ).status_code
            == 200
        )
        if action == "pay":
            assert (
                _action(
                    client,
                    superuser_token_headers,
                    "pay",
                    company_id=bundle.company.id,
                    month=label,
                ).status_code
                == 200
            )

    # M5 is a first calculation and succeeds after the earlier failure.
    add_monthly_inputs(
        db, company_id=bundle.company.id, month=months[4], employees=[person]
    )
    lock_attendance(db, company=bundle.company, month=months[4], employees=[person])
    last_label = _month_label(months[4])

    response = client.post(
        _url("/months/recalculate-all"),
        headers=superuser_token_headers,
        json={"company_id": str(bundle.company.id)},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["recalculated_count"] == 2
    assert body["skipped_count"] == 2
    assert body["failed_count"] == 1
    outcomes = {item["month"]: item for item in body["data"]}
    assert outcomes[first_label]["outcome"] == "recalculated"
    assert outcomes[failed_label]["outcome"] == "failed"
    assert outcomes[failed_label]["error_code"] == "attendance_month_missing"
    assert outcomes[_month_label(months[2])]["outcome"] == "skipped"
    assert outcomes[_month_label(months[2])]["hint"] == "请先取消确认"
    assert outcomes[_month_label(months[3])]["outcome"] == "skipped"
    assert "解锁" in outcomes[_month_label(months[3])]["hint"]
    assert outcomes[last_label]["outcome"] == "recalculated"

    db.expire_all()
    first_runs = db.exec(
        select(PayrollCalcRun)
        .where(col(PayrollCalcRun.payroll_month_id) == first_month.id)
        .order_by(col(PayrollCalcRun.started_at).asc())
    ).all()
    assert [run.trigger for run in first_runs] == [
        PayrollCalcRunTrigger.INITIAL,
        PayrollCalcRunTrigger.MANUAL,
    ]
    failed_month = db.exec(
        select(PayrollMonth).where(
            col(PayrollMonth.company_id) == bundle.company.id,
            col(PayrollMonth.month) == months[1],
        )
    ).one()
    failed_runs = db.exec(
        select(PayrollCalcRun).where(
            col(PayrollCalcRun.payroll_month_id) == failed_month.id
        )
    ).all()
    assert len(failed_runs) == 1
    assert failed_runs[0].error_code == "attendance_month_missing"
    assert failed_month.status is PayrollMonthStatus.DRAFT

    last_month = db.exec(
        select(PayrollMonth).where(
            col(PayrollMonth.company_id) == bundle.company.id,
            col(PayrollMonth.month) == months[4],
        )
    ).one()
    last_runs = db.exec(
        select(PayrollCalcRun).where(
            col(PayrollCalcRun.payroll_month_id) == last_month.id
        )
    ).all()
    assert [run.trigger for run in last_runs] == [PayrollCalcRunTrigger.INITIAL]
    assert last_month.status is PayrollMonthStatus.CALCULATED


def _restore_locked_attendance(
    db: Session, *, company_id: uuid.UUID, month: date
) -> None:
    """Restore the fixture's locked attendance after a real API unlock.

    The attendance fixture writes the monthly summary and lock snapshot
    directly (without roster data), so the only way back to its locked state
    is to restore the row; the payroll failure path under test still used the
    public unlock endpoint.
    """
    db.expire_all()
    month_row = db.exec(
        select(AttendanceMonth).where(
            col(AttendanceMonth.company_id) == company_id,
            col(AttendanceMonth.month) == month,
        )
    ).one()
    month_row.status = AttendanceMonthStatus.LOCKED
    month_row.is_stale = False
    db.add(month_row)
    db.commit()


def test_recalculate_all_retries_a_calculated_month_after_latest_failure(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    current = current_payroll_month()
    bundle, _people = _setup(db, month=current)
    label = _month_label(current)
    assert (
        _calculate(
            client,
            superuser_token_headers,
            company_id=bundle.company.id,
            month=label,
        ).status_code
        == 200
    )

    _unlock_attendance(client, superuser_token_headers, bundle.company.id, month=label)
    failed = _calculate(
        client,
        superuser_token_headers,
        company_id=bundle.company.id,
        month=label,
    )
    assert failed.status_code == 409, failed.text
    _restore_locked_attendance(db, company_id=bundle.company.id, month=current)

    month = _get_month(
        client,
        superuser_token_headers,
        company_id=bundle.company.id,
        month=label,
    ).json()
    assert month["latest_run_failed"] is True
    assert month["needs_recalc"] is False

    response = client.post(
        _url("/months/recalculate-all"),
        headers=superuser_token_headers,
        json={"company_id": str(bundle.company.id)},
    )
    assert response.status_code == 200, response.text
    outcomes = {item["month"]: item for item in response.json()["data"]}
    assert outcomes[label]["outcome"] == "recalculated"

    recovered = _get_month(
        client,
        superuser_token_headers,
        company_id=bundle.company.id,
        month=label,
    ).json()
    assert recovered["latest_run_failed"] is False
    assert recovered["latest_success_run"]["id"] != month["latest_calc_run"]["id"]


def test_paid_snapshot_makes_a_current_month_historical_for_staleness(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    current = current_payroll_month()
    bundle, _people = _setup(db, month=current)
    label = _month_label(current)
    assert (
        _calculate(
            client,
            superuser_token_headers,
            company_id=bundle.company.id,
            month=label,
        ).status_code
        == 200
    )
    assert (
        _action(
            client,
            superuser_token_headers,
            "confirm",
            company_id=bundle.company.id,
            month=label,
        ).status_code
        == 200
    )
    assert (
        _action(
            client,
            superuser_token_headers,
            "pay",
            company_id=bundle.company.id,
            month=label,
        ).status_code
        == 200
    )
    assert (
        _action(
            client,
            superuser_token_headers,
            "unlock",
            company_id=bundle.company.id,
            month=label,
            body={"reason": "复核"},
        ).status_code
        == 200
    )

    # A confirmed month that has ever been paid is historical: a stored
    # configuration flag is not actionable and never marks it for recalc.
    month_row = db.exec(
        select(PayrollMonth).where(
            col(PayrollMonth.company_id) == bundle.company.id,
            col(PayrollMonth.month) == current,
        )
    ).one()
    month_row.config_stale = True
    db.add(month_row)
    db.commit()

    body = _get_month(
        client,
        superuser_token_headers,
        company_id=bundle.company.id,
        month=label,
    ).json()
    assert body["latest_snapshot"]["version"] == 1
    assert body["config_stale"] is False
    assert body["needs_recalc"] is False


def test_month_list_filters_by_year(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    company = create_company(db)
    create_payroll_month(db, company=company, month=date(2025, 12, 1))
    create_payroll_month(db, company=company, month=date(2026, 1, 1))

    response = client.get(
        _url("/months/"),
        headers=superuser_token_headers,
        params={"company_id": str(company.id), "year": 2026},
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["count"] == 1
    assert body["data"][0]["month"] == "2026-01"
    assert body["data"][0]["exists"] is True

    all_months = client.get(
        _url("/months/"),
        headers=superuser_token_headers,
        params={"company_id": str(company.id)},
    ).json()
    assert [item["month"] for item in all_months["data"]] == ["2026-01", "2025-12"]


def test_history_endpoints_return_contract_shapes(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    bundle, _people = _setup(db)
    created = _calculate(client, superuser_token_headers, company_id=bundle.company.id)
    assert created.status_code == 200
    run_id = created.json()["id"]

    runs = _runs(client, superuser_token_headers, company_id=bundle.company.id).json()
    assert set(runs["data"][0]) >= {
        "id",
        "company_id",
        "payroll_month_id",
        "month",
        "trigger",
        "status",
        "config_snapshot_version",
        "input_version",
        "attendance",
        "started_at",
        "finished_at",
        "summary",
    }
    assert runs["data"][0]["config_snapshot"] is None

    detail = client.get(
        _url(f"/calc-runs/{run_id}"),
        headers=superuser_token_headers,
        params={"company_id": str(bundle.company.id), "include_snapshot": True},
    )
    assert detail.status_code == 200, detail.text
    assert detail.json()["config_snapshot"]["field_defs"]
    assert detail.json()["input_snapshot"]["employee_ids"]

    empty_company = create_company(db)
    assert _runs(
        client,
        superuser_token_headers,
        company_id=empty_company.id,
    ).json() == {"data": [], "count": 0}
    assert client.get(
        _url(f"/months/{MONTH}/snapshots/"),
        headers=superuser_token_headers,
        params={"company_id": str(empty_company.id)},
    ).json() == {"data": [], "count": 0}
    assert client.get(
        _url(f"/months/{MONTH}/events/"),
        headers=superuser_token_headers,
        params={"company_id": str(empty_company.id)},
    ).json() == {"data": [], "count": 0}


def test_history_is_company_isolated(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    bundle, _people = _setup(db)
    run = _calculate(
        client, superuser_token_headers, company_id=bundle.company.id
    ).json()
    other = create_company(db)

    for path in (f"/calc-runs/{run['id']}", f"/snapshots/{uuid.uuid4()}"):
        response = client.get(
            _url(path),
            headers=superuser_token_headers,
            params={"company_id": str(other.id)},
        )
        assert response.status_code == 404, (path, response.text)
        assert _detail(response)["code"] == "not_found"

    month = _get_month(client, superuser_token_headers, company_id=other.id).json()
    assert month["exists"] is False
    assert month["status"] == "draft"

    assert (
        _action(
            client, superuser_token_headers, "confirm", company_id=other.id
        ).status_code
        == 409
    )
    assert client.get(
        _url("/months/"),
        headers=superuser_token_headers,
        params={"company_id": str(other.id)},
    ).json() == {"data": [], "count": 0}


def test_events_are_append_only_rows(
    client: TestClient, superuser_token_headers: dict[str, str], db: Session
) -> None:
    bundle, _people = _setup(db)
    assert (
        _calculate(
            client, superuser_token_headers, company_id=bundle.company.id
        ).status_code
        == 200
    )
    assert (
        _action(
            client, superuser_token_headers, "confirm", company_id=bundle.company.id
        ).status_code
        == 200
    )
    assert (
        _action(
            client, superuser_token_headers, "unconfirm", company_id=bundle.company.id
        ).status_code
        == 200
    )

    events = db.exec(
        select(PayrollMonthEvent).order_by(
            col(PayrollMonthEvent.created_at).asc(),
            col(PayrollMonthEvent.id).asc(),
        )
    ).all()
    assert [event.event for event in events] == [
        PayrollMonthEventType.CONFIRMED,
        PayrollMonthEventType.UNCONFIRMED,
    ]
    assert all(event.from_status in {"calculated", "confirmed"} for event in events)
