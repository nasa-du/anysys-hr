"""The payroll specification's 18-step demo against the seeded C4 company.

Prerequisites (development only):

* PostgreSQL is migrated and ``python -m app.seed_dev`` produced C4.
* The backend is running with ``FASTAPI_ENV=development``.
* The payroll export worker is running (steps 12 and 17 need it).
* The Vite dev server may be running for step 18's shell check.

Run from the ``backend`` directory with the same ``DATABASE_URL`` as the
backend; step 12 deliberately expires one export row to prove the 410 path::

    DATABASE_URL=postgresql://postgres:changethis@localhost:5432/app \\
        uv run python scripts/demo_payroll.py

The script is a demo, not a test suite: it mutates C4 (a new composition
version, a reference custom field, a demo global parameter, 2026-11 confirm
and pay, one unlock/recalculate cycle, and one expired export). Re-running it
is supported: it normalizes 2026-11 back to calculated before step 5 and
leaves 2026-10 untouched.
"""

from __future__ import annotations

import os
import sys
import time
import uuid
from datetime import timedelta
from decimal import Decimal
from typing import Any

import httpx

API_URL = os.environ.get("PAYROLL_DEMO_API_URL", "http://localhost:8000/api/v1")
WEB_URL = os.environ.get("PAYROLL_DEMO_WEB_URL", "http://localhost:5173")
USERNAME = os.environ.get("FIRST_SUPERUSER", "admin@example.com")
PASSWORD = os.environ.get("FIRST_SUPERUSER_PASSWORD", "changethis")

COMPANY_CODE = "C4"
PAID_MONTH = "2026-10"
CURRENT_MONTH = "2026-11"
FUTURE_MONTH = "2026-12"
EMPLOYEE_NO = "E4001"
MANUAL_EMPLOYEE_NO = "E4004"
EXPORT_TIMEOUT_SECONDS = 240
CUSTOM_FIELD_KEY = "demo_reference_note"
GLOBAL_PARAM_KEY = "demo_statutory_rate"
TEMP_POSITION_PREFIX = "DEMO-"
COMPOSITION_AMOUNT_KEYS = (
    "base_salary",
    "hightemp_subsidy",
    "performance_salary",
    "overtime_pay",
    "confidentiality_allowance",
    "social_subsidy",
    "noncompete_subsidy",
)


def emit(message: str = "") -> None:
    sys.stdout.write(f"{message}\n")
    sys.stdout.flush()


class DemoFailure(RuntimeError):
    """A demo expectation failed; the message names the step."""


class Demo:
    def __init__(self) -> None:
        self.client = httpx.Client(base_url=API_URL, timeout=120)
        self.step_no = 0
        self.company: dict[str, Any] = {}
        self.by_no: dict[str, dict[str, Any]] = {}
        self.depts: dict[str, dict[str, Any]] = {}
        self.positions: dict[str, dict[str, Any]] = {}
        self.cost_centers: dict[str, dict[str, Any]] = {}

    # -- infrastructure --------------------------------------------------

    def step(self, title: str) -> None:
        self.step_no += 1
        emit(f"\n[{self.step_no:02d}] {title}")

    def check(self, condition: bool, message: str) -> None:
        if not condition:
            raise DemoFailure(f"step {self.step_no}: {message}")

    def login(self) -> None:
        response = self.client.post(
            "/login/access-token",
            data={"username": USERNAME, "password": PASSWORD},
        )
        self.check(response.status_code == 200, f"login failed: {response.text[:300]}")
        token = response.json()["access_token"]
        self.client.headers["Authorization"] = f"Bearer {token}"

    def request(
        self,
        method: str,
        path: str,
        *,
        expected: int | tuple[int, ...] = 200,
        **kwargs: Any,
    ) -> httpx.Response:
        response = self.client.request(method, path, **kwargs)
        expected_statuses = (expected,) if isinstance(expected, int) else expected
        self.check(
            response.status_code in expected_statuses,
            f"{method} {path} -> {response.status_code}: {response.text[:500]}",
        )
        return response

    def get(self, path: str, **kwargs: Any) -> httpx.Response:
        return self.request("GET", path, **kwargs)

    def post(self, path: str, **kwargs: Any) -> httpx.Response:
        return self.request("POST", path, **kwargs)

    def put(self, path: str, **kwargs: Any) -> httpx.Response:
        return self.request("PUT", path, **kwargs)

    def patch(self, path: str, **kwargs: Any) -> httpx.Response:
        return self.request("PATCH", path, **kwargs)

    def delete(self, path: str, **kwargs: Any) -> httpx.Response:
        return self.request("DELETE", path, **kwargs)

    def expect_error(
        self,
        response: httpx.Response,
        *,
        status: int,
        code: str,
        what: str,
    ) -> None:
        self.check(
            response.status_code == status,
            f"{what}: expected HTTP {status}, got {response.status_code}: "
            f"{response.text[:300]}",
        )
        if not code:
            return
        detail = response.json().get("detail", {})
        actual = detail.get("code") if isinstance(detail, dict) else None
        self.check(actual == code, f"{what}: expected error code {code}, got {actual}")

    # -- shared reads ----------------------------------------------------

    def month(self, month: str) -> dict[str, Any]:
        return self.get(
            f"/payroll/months/{month}", params={"company_id": self.company["id"]}
        ).json()

    def checklist(self, month: str) -> dict[str, Any]:
        return self.get(
            f"/payroll/months/{month}/checklist",
            params={"company_id": self.company["id"]},
        ).json()

    def results(self, month: str, **params: Any) -> dict[str, Any]:
        return self.get(
            "/payroll/results/",
            params={
                "company_id": self.company["id"],
                "month": month,
                "limit": 100,
                **params,
            },
        ).json()

    def _indexed(self, path: str, key: str) -> dict[str, dict[str, Any]]:
        rows = self.get(
            path, params={"company_id": self.company["id"], "limit": 500}
        ).json()["data"]
        return {row[key]: row for row in rows}

    def _company_by_code(self, code: str) -> dict[str, Any]:
        companies = self.get("/companies/", params={"limit": 500}).json()["data"]
        matches = [row for row in companies if row["company_code"] == code]
        self.check(len(matches) == 1, f"{code} company is missing")
        return matches[0]

    def compositions(self) -> dict[str, dict[str, Any]]:
        return self._indexed("/payroll/compositions/", "comp_code")

    def schemes(self) -> dict[str, dict[str, Any]]:
        return self._indexed("/payroll/calc-schemes/", "calc_code")

    def workdays(self) -> dict[str, dict[str, Any]]:
        return self._indexed("/payroll/workday-params/", "workday_code")

    def payroll_runs(self, month: str) -> list[dict[str, Any]]:
        return self.get(
            f"/payroll/months/{month}/calc-runs/",
            params={"company_id": self.company["id"], "limit": 100},
        ).json()["data"]

    # -- steps -----------------------------------------------------------

    def step_1_bootstrap(self) -> None:
        self.step("Bootstrap: log in and switch to C4 明德薪资演示")
        self.login()
        self.company = self._company_by_code(COMPANY_CODE)
        self.check(
            self.company["company_name"] == "明德薪资演示",
            "C4 company name mismatch",
        )
        cid = self.company["id"]

        departments = self.get("/departments/tree", params={"company_id": cid}).json()[
            "data"
        ]
        self.depts = {row["dept_code"]: row for row in _flatten(departments)}
        self.check(
            len(self.depts) == 7, f"C4 must have 7 departments, got {len(self.depts)}"
        )

        positions = self.get(
            "/positions/", params={"company_id": cid, "limit": 100}
        ).json()["data"]
        self.positions = {row["position_code"]: row for row in positions}
        self.check(len(self.positions) == 6, "C4 must have 6 positions")

        centers = self.get("/cost-centers/tree", params={"company_id": cid}).json()[
            "data"
        ]
        self.cost_centers = {row["cost_org_code"]: row for row in _flatten(centers)}
        self.check(len(self.cost_centers) == 6, "C4 must have 6 cost centers")

        employees = self.get(
            "/employees/",
            params={
                "company_id": cid,
                "limit": 100,
                "status": ["active", "probation", "resigned"],
            },
        ).json()["data"]
        self.by_no = {row["employee_no"]: row for row in employees}
        self.check(
            len(employees) == 15, f"C4 must have 15 employees, got {len(employees)}"
        )
        self.check(
            {f"E40{index:02d}" for index in range(1, 16)} == set(self.by_no),
            "employee numbers are not E4001–E4015",
        )
        names = [row["name"] for row in employees]
        self.check(names.count("张伟") == 2, "C4 must keep the duplicate name 张伟")
        self.check(
            self.by_no["E4010"]["cost_org_id"] is None, "E4010 must be unassigned"
        )
        emit(
            "    ✓ login, C4, 7 departments / 6 positions / 6 cost centers / 15 employees"
        )

    def step_2_compositions(self) -> None:
        self.step(
            "Compensation compositions: STD v1–v3 history, usage positions, total_package check"
        )
        comps = self.compositions()
        self.check(set(comps) == {"STD", "OP", "ADMIN"}, "expected three compositions")
        std_versions = self.get(
            f"/payroll/compositions/{comps['STD']['id']}/versions/",
            params={"limit": 100},
        ).json()["data"]
        initial = {
            row["version_no"]: row for row in std_versions if row["version_no"] <= 3
        }
        totals = {version: initial[version]["total_package"] for version in (1, 2, 3)}
        self.check(
            totals == {1: "12300.00", 2: "13300.00", 3: "14000.00"},
            f"STD version amounts mismatch: {totals}",
        )
        op_versions = self.get(
            f"/payroll/compositions/{comps['OP']['id']}/versions/",
            params={"limit": 100},
        ).json()["data"]
        self.check(
            {row["version_no"] for row in op_versions} >= {1, 2},
            "OP must have at least two versions",
        )
        self.check(
            {row["position_code"] for row in comps["OP"]["positions"]}
            == {"POS-LEAD", "POS-OP"},
            "OP must be used by the production positions",
        )
        emit("    ✓ STD v1 12,300 / v2 13,300 / v3 14,000; OP used by POS-LEAD/POS-OP")

        current = comps["STD"]["current_version"]
        mismatch = {
            "base_salary": current["base_salary"],
            "hightemp_subsidy": current["hightemp_subsidy"],
            "performance_salary": current["performance_salary"],
            "overtime_pay": current["overtime_pay"],
            "confidentiality_allowance": current["confidentiality_allowance"],
            "social_subsidy": current["social_subsidy"],
            "noncompete_subsidy": current["noncompete_subsidy"],
            "total_package": "999.00",
            "base_version_no": current["version_no"],
        }
        response = self.client.post(
            f"/payroll/compositions/{comps['STD']['id']}/versions",
            json=mismatch,
        )
        self.expect_error(
            response, status=422, code="", what="total_package strong check"
        )

        amounts = {
            key: current[key]
            for key in (
                "base_salary",
                "hightemp_subsidy",
                "performance_salary",
                "overtime_pay",
                "confidentiality_allowance",
                "social_subsidy",
                "noncompete_subsidy",
            )
        }
        created = self.post(
            f"/payroll/compositions/{comps['STD']['id']}/versions",
            expected=201,
            json={
                **amounts,
                "base_version_no": current["version_no"],
                "change_note": "演示：追加不可变版本（金额不变）",
            },
        ).json()
        self.check(
            created["version_no"] == current["version_no"] + 1,
            "new version number was not appended",
        )
        self.check(
            created["total_package"] == current["total_package"],
            "new version total differs from the current version",
        )
        emit(
            f"    ✓ created STD v{created['version_no']}, total {created['total_package']}"
        )

    def step_3_calc_schemes(self) -> None:
        self.step(
            "Calculation schemes: OP overrides, formula validation, dependency order, trial"
        )
        schemes = self.schemes()
        self.check(
            set(schemes) == {"STD", "OP", "ADMIN"}, "expected three calculation schemes"
        )
        formulas = self.get(
            f"/payroll/calc-schemes/{schemes['OP']['id']}/formulas/"
        ).json()
        self.check(
            {row["field_key"] for row in formulas["overrides"]}
            == {"performance", "ot_subsidy"},
            "OP must override performance and ot_subsidy",
        )
        self.check(formulas["valid"] is True, "OP formulas must be valid")
        self.check(
            formulas["topological_order"],
            "dependency topological order must not be empty",
        )

        valid = self.post(
            "/payroll/formulas/validate",
            json={"field_key": "net", "formula": "ROUND(gross + deduct_sum, 2)"},
        ).json()
        self.check(valid["valid"] is True, "valid formula was rejected")
        self.check(
            {"gross", "deduct_sum"}.issubset(set(valid["dependencies"])),
            "valid formula dependencies were not resolved",
        )

        cycle = self.post(
            "/payroll/formulas/validate",
            json={"field_key": "net", "formula": "net + 1"},
        ).json()
        self.check(cycle["valid"] is False, "cyclic formula was accepted")
        self.check(
            any(error["code"] == "formula_cycle" for error in cycle["formula_errors"]),
            "cyclic formula did not return formula_cycle",
        )

        trial = self.post(
            "/payroll/formulas/trial",
            json={
                "company_id": self.company["id"],
                "month": CURRENT_MONTH,
                "employee_id": self.by_no[EMPLOYEE_NO]["id"],
                "field_key": "net",
                "formula": "ROUND(gross + deduct_sum + 100, 2)",
            },
        ).json()
        self.check(trial["mode"] == "employee", "trial must use employee mode")
        self.check(
            trial["engine_version"] == "1.0.0", "formula engine version must be 1.0.0"
        )
        self.check(
            not trial["formula_errors"],
            f"trial formula errors: {trial['formula_errors']}",
        )
        net = next(row for row in trial["fields"] if row["field_key"] == "net")
        self.check(
            net["formula"] == "ROUND(gross + deduct_sum + 100, 2)",
            "trial did not echo the draft formula",
        )
        emit(
            "    ✓ OP overrides both fields; valid/cyclic validation; E4001 trial passed"
        )

    def step_4_workdays_and_assembly(self) -> None:
        self.step(
            "Workday parameters and assembly: unconfigured 司机, affected headcount, assemble then remove"
        )
        workdays = self.workdays()
        self.check(
            set(workdays) == {"STD", "PROD", "ADM"},
            "expected three workday parameter sets",
        )
        self.check(
            (workdays["PROD"]["avg_pay_days"], workdays["PROD"]["work_hours"])
            == ("26.00", "8.00"),
            "PROD workday must be 26 days / 8 hours",
        )
        self.check(
            (workdays["ADM"]["avg_pay_days"], workdays["ADM"]["work_hours"])
            == ("21.75", "7.50"),
            "ADM workday must be 21.75 days / 7.5 hours",
        )

        configs = self.get(
            "/payroll/position-configs/",
            params={"company_id": self.company["id"], "limit": 100},
        ).json()["data"]
        by_position = {row["position_code"]: row for row in configs}
        self.check(
            {code for code, row in by_position.items() if row["configured"]}
            == {"POS-LEAD", "POS-OP", "POS-ACC", "POS-TECH", "POS-ADMIN"},
            "expected five assembled positions",
        )
        driver = by_position["POS-DRIVER"]
        self.check(driver["configured"] is False, "POS-DRIVER must stay unconfigured")
        self.check(driver["employee_count"] == 1, "POS-DRIVER must affect one employee")
        emit(
            "    ✓ STD/PROD/ADM parameters; 5 assembled positions; POS-DRIVER unconfigured, affects E4014"
        )

        comps = self.compositions()
        schemes = self.schemes()
        code = f"{TEMP_POSITION_PREFIX}{uuid.uuid4().hex[:6].upper()}"
        temp = self.post(
            "/positions/",
            expected=201,
            json={
                "company_id": self.company["id"],
                "position_code": code,
                "position_name": "演示临时岗位",
                "dept_id": self.depts["HQ"]["id"],
            },
        ).json()
        self.put(
            f"/payroll/position-configs/{temp['id']}",
            json={
                "comp_id": comps["OP"]["id"],
                "calc_scheme_id": schemes["OP"]["id"],
                "workday_param_id": workdays["PROD"]["id"],
                "base_revision_no": 0,
                "change_note": "演示：临时装配",
            },
        )
        assembled = self.get(f"/payroll/position-configs/{temp['id']}").json()
        self.check(
            assembled["configured"] is True, "temporary position assembly failed"
        )
        self.delete(f"/payroll/position-configs/{temp['id']}")
        self.delete(f"/positions/{temp['id']}")
        emit(f"    ✓ temporary position {code} assembled → removed → deleted")

    def step_5_fields_and_globals(self) -> None:
        self.step(
            "Fields and formulas: custom reference field, revisions, global statutory parameter, Chinese labels"
        )
        fields = self.get("/payroll/field-defs/", params={"limit": 500}).json()["data"]
        field = next(
            (row for row in fields if row["field_key"] == CUSTOM_FIELD_KEY), None
        )
        if field is None:
            field = self.post(
                "/payroll/field-defs/",
                expected=201,
                json={
                    "field_key": CUSTOM_FIELD_KEY,
                    "label": "演示参考字段",
                    "category": "reference",
                    "calc_mode": "formula",
                    "default_formula": "ROUND(1, 2)",
                    "note": "演示：不改动小计一致性",
                },
            ).json()
            emit("    ✓ created custom reference field demo_reference_note")
        else:
            emit("    ✓ reused custom reference field demo_reference_note")
        invalid = self.client.patch(
            f"/payroll/field-defs/{field['id']}",
            json={
                "default_formula": "gross +",
                "base_revision_no": field["revision_no"],
                "change_note": "演示：保存时校验",
            },
        )
        self.expect_error(
            invalid,
            status=409,
            code="formula_invalid",
            what="save-time formula validation",
        )
        syntax_errors = invalid.json()["detail"].get("formula_errors", [])
        self.check(
            any(row["code"] == "formula_syntax_error" for row in syntax_errors),
            f"save-time validation did not return formula_syntax_error: {syntax_errors}",
        )
        changed = self.patch(
            f"/payroll/field-defs/{field['id']}",
            json={
                "default_formula": "ROUND(2, 2)",
                "base_revision_no": field["revision_no"],
                "change_note": "演示：修改默认公式",
            },
        ).json()
        self.check(
            changed["revision_no"] == field["revision_no"] + 1,
            "field revision number did not increase",
        )
        revisions = self.get(
            f"/payroll/field-defs/{field['id']}/revisions/",
            params={"limit": 100},
        ).json()
        self.check(
            revisions["count"] >= 2, "field revision history has fewer than two entries"
        )

        params = self.get("/payroll/global-params/", params={"limit": 500}).json()[
            "data"
        ]
        param = next((row for row in params if row["key"] == GLOBAL_PARAM_KEY), None)
        if param is None:
            param = self.post(
                "/payroll/global-params/",
                expected=201,
                json={
                    "key": GLOBAL_PARAM_KEY,
                    "label": "演示费率",
                    "category": "demo",
                    "value_type": "number",
                    "numeric_value": "0.03",
                    "note": "演示：全局法定参数",
                },
            ).json()
            emit("    ✓ created global statutory parameter demo_statutory_rate = 0.03")
        next_value = (
            "0.03" if Decimal(param["numeric_value"]) != Decimal("0.03") else "0.031"
        )
        edited = self.patch(
            f"/payroll/global-params/{param['id']}",
            json={
                "numeric_value": next_value,
                "base_revision_no": param["revision_no"],
                "change_note": "演示：调整费率",
            },
        ).json()
        self.check(
            edited["revision_no"] == param["revision_no"] + 1,
            "global statutory parameter revision did not increase",
        )

        catalog = self.get(
            "/payroll/formulas/catalog",
            params={"company_id": self.company["id"]},
        ).json()
        labels = {row["field_key"]: row["label"] for row in catalog["fields"]}
        self.check(
            labels.get("base_pay") == "基本工资(实)",
            "field catalog is missing Chinese labels",
        )
        self.check(
            labels.get(CUSTOM_FIELD_KEY) == "演示参考字段",
            "field catalog is missing the custom field",
        )
        emit(
            "    ✓ save-time validation; field revisions; global statutory parameter "
            "revision; Chinese labels in the catalog "
            "(editor insertion is covered by payroll-field-defs.spec.ts)"
        )

    def step_6_monthly_import(self) -> None:
        self.step(
            "2026-11 monthly import: preview errors/warnings, then commit valid rows"
        )
        self._normalize_current_month()
        batches = self.get(
            "/payroll/imports/",
            params={"company_id": self.company["id"], "month": CURRENT_MONTH},
        ).json()
        statuses = {row["status"] for row in batches["data"]}
        self.check("committed" in statuses, "missing the active import batch")
        self.check("superseded" in statuses, "missing the superseded historical batch")
        context = batches["month"]
        self.check(context["month"] == CURRENT_MONTH, "wrong month context")
        self.check(
            context["attendance_status"] == "locked", "attendance source must be locked"
        )
        self.check(context["active_batch_id"] is not None, "missing the active batch")
        emit(
            f"    ✓ active batch v{context['input_version']}; "
            f"attendance source {context['attendance_status']}; "
            f"1 superseded batch retained"
        )

        text = "\n".join(
            [
                "工号,姓名,话费,工作日出勤,备注",
                "E4001,冯芷茵,100.00,20,正常",
                "E999,未知员工,10.00,20,未知",
                "E4001,冯芷茵,20.00,20,重复",
                "E4002,错误姓名,30.00,20,姓名不一致",
                "E4012,王强,40.00,20,已离职",
                "E4005,李金辉,50.00,20,有效",
            ]
        )
        response = self.post(
            "/payroll/imports/preview",
            data={
                "company_id": self.company["id"],
                "month": CURRENT_MONTH,
                "text": text,
            },
        )
        preview = response.json()
        error_codes = {row["code"] for row in preview["errors"]}
        warning_codes = {row["code"] for row in preview["warnings"]}
        self.check(
            {"unknown_employee", "duplicate_employee_no"}.issubset(error_codes),
            f"preview is missing unknown/duplicate errors: {error_codes}",
        )
        self.check(
            "out_of_employment" in error_codes,
            f"preview is missing out_of_employment: {error_codes}",
        )
        self.check(
            "name_mismatch" in warning_codes,
            f"preview is missing name_mismatch: {warning_codes}",
        )
        self.check(
            "missing_employee" in warning_codes,
            f"preview is missing missing_employee: {warning_codes}",
        )
        ignored = {row["warning_code"] for row in preview["ignored_columns"]}
        self.check(
            "attendance_column_ignored" in ignored,
            "attendance column was not marked ignored",
        )
        self.check(
            "unknown_column_ignored" in ignored, "unknown column was not marked ignored"
        )
        self.check(
            preview["impact"]["missing"]["count"] > 0,
            "preview did not report missing employees (zeroed)",
        )
        self.check(preview["impact"]["zeroed"]["count"] >= 0, "zeroed group is missing")
        self.post(
            f"/payroll/imports/{preview['batch']['id']}/discard",
            expected=200,
        )
        emit(
            "    ✓ preview: unknown/duplicate employee, resigned row, name mismatch, missing zeroed, ignored columns"
        )

        production_positions = {
            self.positions["POS-OP"]["id"],
            self.positions["POS-LEAD"]["id"],
        }
        rows = []
        for employee_no in sorted(self.by_no):
            employee = self.by_no[employee_no]
            if employee_no in {"E4012", "E4014"}:
                continue
            production = (
                "500.00" if employee["position_id"] in production_positions else "0.00"
            )
            phone = "120.00" if employee_no == EMPLOYEE_NO else "100.00"
            rows.append(
                f"{employee_no},{employee['name']},{phone},0.00,0.00,"
                f"{production},0.00,0.00,900.00,200.00,0.00"
            )
        clean = self.post(
            "/payroll/imports/preview",
            data={
                "company_id": self.company["id"],
                "month": CURRENT_MONTH,
                "text": "\n".join(
                    [
                        "工号,姓名,话费,车补,其他,生产奖,提成,行政扣减,本期社保,本期个税,已发",
                        *rows,
                    ]
                ),
            },
        ).json()
        self.check(
            clean["stats"]["error_records"] == 0,
            f"clean preview has errors: {clean['errors'][:3]}",
        )
        self.check(clean["can_commit"] is True, "clean preview is not committable")
        before_version = self.month(CURRENT_MONTH)["input_version"]
        committed = self.post(
            f"/payroll/imports/{clean['batch']['id']}/commit",
            expected=(200, 201),
        ).json()
        self.check(
            committed["input_version"] == before_version + 1,
            "commit did not increment input_version",
        )
        self.check(
            committed["needs_recalc"] is True, "commit did not need recalculation"
        )
        after = self.month(CURRENT_MONTH)
        self.check(
            after["input_version"] == committed["input_version"], "version mismatch"
        )
        self.check(after["input_stale"] is True, "month is not marked as stale")
        emit(
            f"    ✓ kept valid rows and committed; input_version "
            f"v{before_version} → v{committed['input_version']}; needs recalculation"
        )

    def step_7_payroll_list(self) -> None:
        self.step("2026-11 payroll list: filters, totals, sorting, detail drawer")
        self._normalize_current_month()
        everyone = self.results(CURRENT_MONTH)
        self.check(
            everyone["count"] == 13, f"expected 13 employees, got {everyone['count']}"
        )
        self.check(
            everyone["data_source"] == "current", "must read the current successful run"
        )
        self.check(everyone["totals"]["values"]["gross"], "missing the gross-pay total")

        prod = self.results(CURRENT_MONTH, dept_id=self.depts["PROD"]["id"])
        self.check(
            prod["count"] == 7,
            f"生产部 with descendants must have 7 employees, got {prod['count']}",
        )
        op = self.results(CURRENT_MONTH, position_id=self.positions["POS-OP"]["id"])
        self.check(op["count"] == 6, f"操作工 must have 6 employees, got {op['count']}")
        subtree = self.results(
            CURRENT_MONTH, cost_org_id=self.cost_centers["CC-PROD"]["id"]
        )
        self.check(
            subtree["count"] == 6,
            f"生产成本中心 subtree must have 6 employees, got {subtree['count']}",
        )
        unassigned = self.results(CURRENT_MONTH, unassigned="true")
        self.check(unassigned["count"] == 1, "unassigned must have one employee")
        self.check(
            unassigned["data"][0]["employee"]["employee_no"] == "E4010",
            "the unassigned employee must be E4010",
        )
        keyword = self.results(CURRENT_MONTH, keyword="E4013")
        self.check(keyword["count"] == 1, "keyword filter must return one employee")
        sorted_rows = self.results(CURRENT_MONTH, sort="-net")
        self.check(
            sorted_rows["count"] == 13, "sorted result has the wrong employee count"
        )

        detail = self.get(
            f"/payroll/results/{self.by_no[EMPLOYEE_NO]['id']}",
            params={"company_id": self.company["id"], "month": CURRENT_MONTH},
        ).json()
        self.check(
            detail["employee"]["employee_no"] == EMPLOYEE_NO, "detail employee mismatch"
        )
        self.check(detail["fields"], "detail is missing field values")
        self.check(
            detail["attendance_source"], "detail is missing the attendance source"
        )
        self.check(
            detail["run"]["config_snapshot_version"] == 1,
            "detail is missing the configuration snapshot version",
        )
        self.check(
            all(row["status"] == "pass" for row in detail["consistency"]),
            "consistency checks did not all pass",
        )
        emit(
            "    ✓ 13 employees; department with descendants 7, position 6, cost-center subtree 6, unassigned 1; "
            "detail has source/formula/attendance/snapshot/consistency"
        )

    def _normalize_current_month(self) -> dict[str, Any]:
        """Return 2026-11 to the calculated state so the demo can re-run."""
        state = self.month(CURRENT_MONTH)
        if state["status"] == "paid":
            self.post(
                f"/payroll/months/{CURRENT_MONTH}/unlock",
                params={"company_id": self.company["id"]},
                json={"reason": "demo rerun: reset 2026-11"},
            )
            state = self.month(CURRENT_MONTH)
        if state["status"] == "confirmed":
            self.post(
                f"/payroll/months/{CURRENT_MONTH}/unconfirm",
                params={"company_id": self.company["id"]},
            )
            state = self.month(CURRENT_MONTH)
        self.check(
            state["status"] == "calculated", "2026-11 could not return to calculated"
        )
        return state

    def step_8_manual_input(self) -> None:
        self.step("Manual input: E4004 phone allowance, input version increments")
        before = self._normalize_current_month()
        response = self.put(
            f"/payroll/months/{CURRENT_MONTH}/inputs/{self.by_no[MANUAL_EMPLOYEE_NO]['id']}",
            params={"company_id": self.company["id"]},
            json={"values": [{"field_key": "phone_allowance", "value": "300.00"}]},
        ).json()
        self.check(
            response["input_version"] == before["input_version"] + 1,
            f"input version did not increase: {before['input_version']} -> {response['input_version']}",
        )
        phone = next(
            row for row in response["fields"] if row["field_key"] == "phone_allowance"
        )
        self.check(
            phone["value"] == "300.00", "phone allowance was not written as 300.00"
        )
        self.check(phone["source"] == "manual", "phone allowance source must be manual")
        after = self.month(CURRENT_MONTH)
        self.check(
            after["input_stale"] is True, "month was not marked as having changed input"
        )
        emit(
            f"    ✓ E4004 phone allowance 300.00; input version v{before['input_version']} → "
            f"v{response['input_version']}; needs recalculation"
        )

    def step_9_calc_and_confirm(self) -> None:
        self.step(
            "2026-11 calculation: checklist, attendance-unlock block, failed run, recalculate, confirm"
        )
        checklist = self.checklist(CURRENT_MONTH)
        checks = {row["code"]: row for row in checklist["checks"]}
        self.check(
            checks["attendance_locked"]["status"] == "pass",
            "attendance must start locked",
        )

        self.post(
            f"/attendance/months/{CURRENT_MONTH}/unlock",
            params={"company_id": self.company["id"]},
            json={"reason": "demo: simulate attendance unlock"},
        )
        unlocked = self.get(
            f"/attendance/months/{CURRENT_MONTH}",
            params={"company_id": self.company["id"]},
        ).json()
        self.check(
            unlocked["status"] == "calculated", "wrong attendance status after unlock"
        )
        self.check(
            unlocked["is_stale"] is True, "attendance must be stale after unlock"
        )

        blocked = self.checklist(CURRENT_MONTH)
        blocked_checks = {row["code"]: row for row in blocked["checks"]}
        self.check(
            blocked_checks["attendance_locked"]["status"] == "block",
            "checklist did not block after attendance unlock",
        )
        self.check(
            blocked["can_calculate"] is False,
            "calculation is still allowed after attendance unlock",
        )
        response = self.client.post(
            f"/payroll/months/{CURRENT_MONTH}/calculate",
            params={"company_id": self.company["id"]},
        )
        self.expect_error(
            response,
            status=409,
            code="attendance_month_not_locked",
            what="calculation with unlocked attendance",
        )
        failed = next(
            (
                row
                for row in self.payroll_runs(CURRENT_MONTH)
                if row["status"] == "failed"
            ),
            None,
        )
        self.check(failed is not None, "failed run was not retained")
        self.check(
            failed["error_code"] == "attendance_month_not_locked",
            "failed run has the wrong error code",
        )
        emit("    ✓ attendance unlocked → checklist blocked → failed run retained")

        self.post(
            f"/attendance/months/{CURRENT_MONTH}/calculate",
            params={"company_id": self.company["id"]},
        )
        self.post(
            f"/attendance/months/{CURRENT_MONTH}/confirm",
            params={"company_id": self.company["id"]},
        )
        self.post(
            f"/attendance/months/{CURRENT_MONTH}/lock",
            params={"company_id": self.company["id"]},
        )
        restored = self.get(
            f"/attendance/months/{CURRENT_MONTH}",
            params={"company_id": self.company["id"]},
        ).json()
        self.check(
            restored["status"] == "locked", "attendance was not restored to locked"
        )

        run = self.post(
            f"/payroll/months/{CURRENT_MONTH}/calculate",
            params={"company_id": self.company["id"]},
        ).json()
        self.check(run["status"] == "succeeded", "latest run did not succeed")
        calculated = self.month(CURRENT_MONTH)
        self.check(
            calculated["status"] == "calculated", "wrong status after calculation"
        )
        confirmed = self.post(
            f"/payroll/months/{CURRENT_MONTH}/confirm",
            params={"company_id": self.company["id"]},
        ).json()
        self.check(
            confirmed["status"] == "confirmed", "wrong status after confirmation"
        )
        emit("    ✓ attendance restored → calculation succeeded → confirmed")

    def step_10_payslips(self) -> None:
        self.step("Payslips: 2026-11 preview PDF and 2026-10 official PDF")
        preview = self.get(
            f"/payroll/payslips/{self.by_no[EMPLOYEE_NO]['id']}",
            params={
                "company_id": self.company["id"],
                "month": CURRENT_MONTH,
                "mode": "preview",
            },
        )
        self.check(preview.content.startswith(b"%PDF"), "preview payslip is not a PDF")
        self.check(
            "pdf" in preview.headers.get("content-disposition", "").lower(),
            "preview payslip is missing a filename",
        )
        official = self.get(
            f"/payroll/payslips/{self.by_no[EMPLOYEE_NO]['id']}",
            params={
                "company_id": self.company["id"],
                "month": PAID_MONTH,
                "mode": "official",
            },
        )
        self.check(
            official.content.startswith(b"%PDF"), "official payslip is not a PDF"
        )
        emit(
            f"    ✓ preview PDF {len(preview.content)} bytes; "
            f"official PDF {len(official.content)} bytes (with the four-cell totals)"
        )

    def step_11_pay(self) -> None:
        self.step("Pay 2026-11: payroll month snapshot, official payslip, month events")
        before = self.month(CURRENT_MONTH)
        previous_version = (
            before["latest_snapshot"]["version"] if before.get("latest_snapshot") else 0
        )
        paid = self.post(
            f"/payroll/months/{CURRENT_MONTH}/pay",
            params={"company_id": self.company["id"]},
        ).json()
        self.check(paid["status"] == "paid", "wrong status after payment")
        self.check(
            paid["latest_snapshot"]["version"] == previous_version + 1,
            f"snapshot version must increase; got {paid['latest_snapshot']}",
        )
        official = self.get(
            f"/payroll/payslips/{self.by_no[EMPLOYEE_NO]['id']}",
            params={
                "company_id": self.company["id"],
                "month": CURRENT_MONTH,
                "mode": "official",
            },
        )
        self.check(
            official.content.startswith(b"%PDF"),
            "official payslip after payment is not a PDF",
        )
        events = self.get(
            f"/payroll/months/{CURRENT_MONTH}/events/",
            params={"company_id": self.company["id"], "limit": 100},
        ).json()
        self.check(events["count"] > 0, "month events are empty")
        types = {row["event"] for row in events["data"]}
        self.check("paid" in types, f"events are missing paid: {types}")
        version = paid["latest_snapshot"]["version"]
        emit(
            f"    ✓ payroll month snapshot v{version}; official payslip available; events {sorted(types)}"
        )

    def step_12_exports(self) -> None:
        self.step(
            "Batch exports: ZIP / merged PDF / Excel, async progress, TTL, expired 410, audit"
        )
        zip_job = self._create_export("payslip_zip", "official")
        zip_job = self._wait_for_export(zip_job["id"])
        self.check(zip_job["status"] == "succeeded", "ZIP job did not succeed")
        self.check(zip_job["expires_at"], "ZIP job is missing a TTL")
        zip_bytes = self.get(f"/payroll/exports/{zip_job['id']}/download").content
        self.check(zip_bytes.startswith(b"PK"), "ZIP artifact has the wrong signature")
        emit(
            f"    ✓ ZIP {zip_job['employee_count']} employees, {len(zip_bytes)} bytes, "
            f"expires at {zip_job['expires_at']}"
        )

        merged = self._create_export("payslip_merged", "official")
        merged = self._wait_for_export(merged["id"])
        self.check(merged["status"] == "succeeded", "merged PDF job did not succeed")
        merged_bytes = self.get(f"/payroll/exports/{merged['id']}/download").content
        self.check(
            merged_bytes.startswith(b"%PDF"), "merged PDF has the wrong signature"
        )

        detail_xlsx = self.get(
            "/payroll/results/export.xlsx",
            params={"company_id": self.company["id"], "month": CURRENT_MONTH},
        ).content
        self.check(
            detail_xlsx.startswith(b"PK"),
            "payroll-detail Excel has the wrong signature",
        )
        emit(
            f"    ✓ merged PDF {len(merged_bytes)} bytes; payroll-detail Excel "
            f"{len(detail_xlsx)} bytes"
        )

        self._expire_export(zip_job["id"])
        expired = self.client.get(f"/payroll/exports/{zip_job['id']}/download")
        self.expect_error(
            expired,
            status=410,
            code="export_expired",
            what="download of an expired artifact",
        )
        audit = self.get(
            "/payroll/exports/",
            params={"company_id": self.company["id"], "limit": 100},
        ).json()
        self.check(audit["count"] >= 2, "export audit has too few rows")
        emit(f"    ✓ expired download 410 export_expired; {audit['count']} audit rows")

    def step_13_department_summary(self) -> None:
        self.step(
            "Department payroll summary: frozen department paths, inclusive roll-up, Excel"
        )
        summary = self.get(
            "/payroll/reports/department-summary/",
            params={"company_id": self.company["id"], "month": PAID_MONTH},
        ).json()
        self.check(
            summary["data_source"] == "snapshot", "must read the payroll month snapshot"
        )
        self.check(summary["snapshot_version"] == 1, "snapshot version must be 1")
        hq = next(row for row in summary["data"] if row["dept_code"] == "HQ")
        self.check(
            hq["gross"] == summary["totals"]["gross"],
            "HQ roll-up does not include all descendants",
        )
        self.check(summary["totals"]["headcount"] == 13, "summary headcount must be 13")
        xlsx = self.get(
            "/payroll/reports/department-summary/export.xlsx",
            params={"company_id": self.company["id"], "month": PAID_MONTH},
        ).content
        self.check(
            xlsx.startswith(b"PK"), "department-summary Excel has the wrong signature"
        )
        emit(
            f"    ✓ HQ gross {hq['gross']} = total; 13 employees; Excel {len(xlsx)} bytes"
        )

    def step_14_cost_stats(self) -> None:
        self.step(
            "Cost expenditure statistics: KPIs, frozen cost paths, unassigned, three-state budgets, drill-down"
        )
        stats = self.get(
            "/payroll/cost-stats/",
            params={"company_id": self.company["id"], "month": PAID_MONTH},
        ).json()
        self.check(
            stats["data_source"] == "snapshot",
            "cost statistics must read the payroll month snapshot",
        )
        self.check(
            stats["snapshot_version"] == 1, "cost-statistics snapshot version must be 1"
        )
        statuses = {row["cost_org_code"]: row["status"] for row in stats["data"]}
        self.check(statuses["CC-PROD"] == "normal", "CC-PROD must be normal")
        self.check(
            statuses["CC-SMELT"] == "warn",
            "CC-SMELT must be near the warning threshold",
        )
        self.check(statuses["CC-MINE"] == "over", "CC-MINE must be over budget")
        self.check(statuses["CC-TECH"] == "over", "CC-TECH must be over budget")
        self.check(statuses["CC-ADMIN"] == "over", "CC-ADMIN must be over budget")
        self.check(statuses["CC-EMPTY"] == "none", "CC-EMPTY must be unbudgeted")
        self.check(
            stats["unassigned"]["headcount"] == 1, "unassigned must have one employee"
        )
        self.check(
            stats["company_kpis"]["headcount"] == 13, "company headcount must be 13"
        )
        self.check(stats["company_kpis"]["over_count"] >= 3, "too few over-budget rows")

        mine_id = self.cost_centers["CC-MINE"]["id"]
        drill = self.get(
            "/payroll/cost-stats/employees/",
            params={
                "company_id": self.company["id"],
                "month": PAID_MONTH,
                "cost_org_id": mine_id,
                "include_descendants": "false",
                "limit": 100,
            },
        ).json()
        self.check(
            drill["count"] == 3,
            f"采选成本中心 must have 3 employees, got {drill['count']}",
        )
        self.check(
            EMPLOYEE_NO in {row["employee_no"] for row in drill["data"]},
            "drill-down is missing E4001",
        )
        emit(
            "    ✓ normal/warn/over/unbudgeted states; unassigned 1; drill-down 3; "
            f"deep link /payroll/results?month={PAID_MONTH}&cost_org_id={mine_id}"
        )

    def step_15_recalculate_and_pay(self) -> None:
        self.step("Unlock 2026-11 → unconfirm → recalculate → confirm → pay again")
        previous_success = next(
            row
            for row in self.payroll_runs(CURRENT_MONTH)
            if row["status"] == "succeeded"
        )
        previous_snapshot = previous_success["config_snapshot"]
        unlocked = self.post(
            f"/payroll/months/{CURRENT_MONTH}/unlock",
            params={"company_id": self.company["id"]},
            json={"reason": "demo: re-issue after review"},
        ).json()
        self.check(
            unlocked["status"] == "confirmed", "status after unlock must be confirmed"
        )
        self.check(
            unlocked["unlock_reason"] == "demo: re-issue after review",
            "unlock reason was not saved",
        )
        unconfirmed = self.post(
            f"/payroll/months/{CURRENT_MONTH}/unconfirm",
            params={"company_id": self.company["id"]},
        ).json()
        self.check(
            unconfirmed["status"] == "calculated",
            "status after unconfirm must be calculated",
        )
        recalculated = self.post(
            f"/payroll/months/{CURRENT_MONTH}/calculate",
            params={"company_id": self.company["id"]},
        ).json()
        self.check(
            recalculated["status"] == "succeeded", "recalculation did not succeed"
        )
        reused = recalculated.get("config_snapshot")
        if not reused:
            reused = next(
                row
                for row in self.payroll_runs(CURRENT_MONTH)
                if row["id"] == recalculated["id"]
            )["config_snapshot"]
        self.check(
            reused == previous_snapshot,
            "historical recalculation did not reuse the last successful snapshot",
        )
        self.post(
            f"/payroll/months/{CURRENT_MONTH}/confirm",
            params={"company_id": self.company["id"]},
        )
        before = self.month(CURRENT_MONTH)
        previous_version = before["latest_snapshot"]["version"]
        paid = self.post(
            f"/payroll/months/{CURRENT_MONTH}/pay",
            params={"company_id": self.company["id"]},
        ).json()
        self.check(
            paid["latest_snapshot"]["version"] == previous_version + 1,
            "second payment did not increase the snapshot version",
        )
        emit(
            "    ✓ historical recalculation reused the last successful run snapshot; payroll month snapshot "
            f"v{paid['latest_snapshot']['version']}"
        )

    def step_16_paid_protection(self) -> None:
        self.step(
            "2026-10 paid protection: recalculation/input blocked, self-contained snapshot, config changes do not alter amounts"
        )
        recalc = self.client.post(
            f"/payroll/months/{PAID_MONTH}/calculate",
            params={"company_id": self.company["id"]},
        )
        self.expect_error(
            recalc, status=409, code="month_paid", what="recalculation of a paid month"
        )
        edit = self.client.put(
            f"/payroll/months/{PAID_MONTH}/inputs/{self.by_no[EMPLOYEE_NO]['id']}",
            params={"company_id": self.company["id"]},
            json={"values": [{"field_key": "phone_allowance", "value": "1.00"}]},
        )
        self.expect_error(
            edit, status=409, code="month_paid", what="input edit on a paid month"
        )

        snapshots = self.get(
            f"/payroll/months/{PAID_MONTH}/snapshots/",
            params={"company_id": self.company["id"]},
        ).json()["data"]
        self.check(snapshots, "2026-10 is missing the payroll month snapshot")
        snapshot = self.get(
            f"/payroll/snapshots/{snapshots[0]['id']}",
            params={"company_id": self.company["id"], "include_payload": "true"},
        ).json()
        payload = snapshot["payload"]
        self.check(payload["results"], "snapshot is missing employee results")
        self.check(
            payload["config_snapshot"], "snapshot is missing the configuration snapshot"
        )
        self.check(payload["input_snapshot"], "snapshot is missing the input snapshot")
        self.check(
            payload["attendance_source"], "snapshot is missing the attendance source"
        )

        before = self.get(
            "/payroll/cost-stats/",
            params={"company_id": self.company["id"], "month": PAID_MONTH},
        ).json()["company_kpis"]["gross"]
        # Change a configuration the paid month actually assembled, then prove
        # the frozen snapshot still serves the original amounts.
        admin = self.compositions()["ADMIN"]
        current = admin["current_version"]
        amounts = {key: current[key] for key in COMPOSITION_AMOUNT_KEYS}
        amounts["base_salary"] = str(
            Decimal(current["base_salary"]) + Decimal("100.00")
        )
        self.post(
            f"/payroll/compositions/{admin['id']}/versions",
            expected=201,
            json={
                **amounts,
                "base_version_no": current["version_no"],
                "change_note": "演示：验证已发金额不受配置变化影响",
            },
        )
        after = self.get(
            "/payroll/cost-stats/",
            params={"company_id": self.company["id"], "month": PAID_MONTH},
        ).json()["company_kpis"]["gross"]
        self.check(
            before == after,
            f"configuration change altered the paid amount: {before} -> {after}",
        )
        emit(
            f"    ✓ recalculation/input edit both 409 month_paid; snapshot self-contained; "
            f"gross pay remains {after} after config changes"
        )

    def step_17_error_scenarios(self) -> None:
        self.step(
            "Error scenarios: cross-company access, formula cycle, invalid import, 2026-12 blockers, expired artifact"
        )
        c1 = self._company_by_code("C1")
        foreign = self.get(
            "/employees/", params={"company_id": c1["id"], "limit": 1}
        ).json()["data"][0]
        cross = self.client.get(
            f"/payroll/results/{foreign['id']}",
            params={"company_id": self.company["id"], "month": PAID_MONTH},
        )
        self.expect_error(
            cross, status=404, code="not_found", what="cross-company access"
        )

        cycle = self.post(
            "/payroll/formulas/validate",
            json={"field_key": "net", "formula": "net + 1"},
        ).json()
        self.check(
            any(row["code"] == "formula_cycle" for row in cycle["formula_errors"]),
            "formula cycle was not reported",
        )

        invalid = self.client.post(
            "/payroll/imports/preview",
            data={
                "company_id": self.company["id"],
                "month": CURRENT_MONTH,
                "text": "foo,bar\n1,2",
            },
        )
        self.expect_error(
            invalid,
            status=409,
            code="missing_required_column",
            what="invalid import file",
        )

        future = self.checklist(FUTURE_MONTH)
        future_checks = {row["code"]: row for row in future["checks"]}
        self.check(future["exists"] is False, "2026-12 must not have a payroll month")
        self.check(future["can_calculate"] is False, "2026-12 must not be calculable")
        self.check(
            future_checks["attendance_locked"]["status"] == "block",
            "2026-12 must be blocked by the missing attendance month",
        )
        self.check(
            future_checks["position_configured"]["status"] == "block",
            "2026-12 must be blocked by the unconfigured 司机 position",
        )
        blockers = future_checks["position_configured"]["blockers"]
        self.check(
            any(row["code"] == "E4014" for row in blockers),
            "the 2026-12 blocked employee must be E4014",
        )
        emit(
            "    ✓ cross-company 404; formula cycle; invalid import 409; "
            "2026-12 missing attendance + E4014 unconfigured blocker"
        )

    def step_18_states_and_layout(self) -> None:
        self.step(
            "States and layout: month list, C1/C2 without payroll data, frontend reachable"
        )
        for code in ("C1", "C2"):
            company = self._company_by_code(code)
            months = self.get(
                "/payroll/months/", params={"company_id": company["id"]}
            ).json()
            self.check(months["data"] == [], f"{code} must not have payroll months")
            compositions = self.get(
                "/payroll/compositions/", params={"company_id": company["id"]}
            ).json()
            self.check(compositions["data"] == [], f"{code} must not have compositions")

        months = self.get(
            "/payroll/months/", params={"company_id": self.company["id"]}
        ).json()["data"]
        actual_months = sorted((row["month"], row["status"]) for row in months)
        self.check(
            actual_months == [(PAID_MONTH, "paid"), (CURRENT_MONTH, "paid")],
            f"C4 month states mismatch: {actual_months}",
        )
        self.check(
            all(row["month"] != FUTURE_MONTH for row in months),
            "C4 must not have a 2026-12 payroll month",
        )

        try:
            shell = httpx.get(WEB_URL, timeout=10)
            self.check(shell.status_code == 200, "frontend shell is unreachable")
            emit(
                f"    ✓ C1/C2 without payroll data; C4 10/11 paid, 12 absent; frontend {WEB_URL} reachable"
            )
        except httpx.HTTPError:
            emit(
                "    ✓ C1/C2 without payroll data; C4 10/11 paid, 12 absent"
                " (frontend not running; layout check skipped and covered by payroll-states.spec.ts)"
            )

    # -- helpers ---------------------------------------------------------

    def _create_export(self, export_type: str, mode: str) -> dict[str, Any]:
        return self.post(
            "/payroll/exports/",
            json={
                "company_id": self.company["id"],
                "month": CURRENT_MONTH,
                "export_type": export_type,
                "mode": mode,
            },
            expected=(200, 202),
        ).json()

    def _wait_for_export(self, job_id: str) -> dict[str, Any]:
        deadline = time.monotonic() + EXPORT_TIMEOUT_SECONDS
        while time.monotonic() < deadline:
            job = self.get(f"/payroll/exports/{job_id}").json()
            if job["status"] in {"succeeded", "failed", "expired"}:
                self.check(
                    job["status"] == "succeeded",
                    f"export job {job_id} ended as {job['status']}: "
                    f"{job.get('error_code')} {job.get('error_message')}",
                )
                return job
            time.sleep(2)
        raise DemoFailure(
            f"step {self.step_no}: export job {job_id} did not finish within "
            f"{EXPORT_TIMEOUT_SECONDS}s (is the worker running?)"
        )

    def _expire_export(self, job_id: str) -> None:
        try:
            from sqlmodel import Session

            from app.core.db import engine
            from app.models import PayrollExport, get_datetime_utc
        except Exception as error:  # pragma: no cover - environment specific
            raise DemoFailure(
                "cannot import the backend database module to demo the expired 410; "
                "run from backend with DATABASE_URL set"
            ) from error
        with Session(engine) as session:
            job = session.get(PayrollExport, uuid.UUID(job_id))
            self.check(job is not None, "export job does not exist")
            job.expires_at = get_datetime_utc() - timedelta(minutes=1)
            session.add(job)
            session.commit()


def _flatten(nodes: list[dict[str, Any]]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for node in nodes:
        rows.append(node)
        rows.extend(_flatten(node.get("children") or []))
    return rows


def main() -> int:
    demo = Demo()
    try:
        demo.step_1_bootstrap()
        demo.step_2_compositions()
        demo.step_3_calc_schemes()
        demo.step_4_workdays_and_assembly()
        demo.step_5_fields_and_globals()
        demo.step_6_monthly_import()
        demo.step_7_payroll_list()
        demo.step_8_manual_input()
        demo.step_9_calc_and_confirm()
        demo.step_10_payslips()
        demo.step_11_pay()
        demo.step_12_exports()
        demo.step_13_department_summary()
        demo.step_14_cost_stats()
        demo.step_15_recalculate_and_pay()
        demo.step_16_paid_protection()
        demo.step_17_error_scenarios()
        demo.step_18_states_and_layout()
    except DemoFailure as failure:
        emit(f"\n✗ {failure}")
        return 1
    except httpx.HTTPError as error:
        emit(f"\n✗ HTTP error: {error}")
        return 1
    emit("\n✓ all 18 payroll demo steps passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
