"""Payroll route access and foundation boundaries."""

from app.api.deps import get_current_user, payroll_access
from app.main import app


def test_payroll_access_is_the_logged_in_user_dependency() -> None:
    assert payroll_access is get_current_user


def test_payroll_slices_expose_their_contract_endpoints() -> None:
    payroll_paths = {
        path for path in app.openapi()["paths"] if path.startswith("/api/v1/payroll")
    }

    assert payroll_paths == {
        "/api/v1/payroll/formulas/catalog",
        "/api/v1/payroll/formulas/validate",
        "/api/v1/payroll/formulas/trial",
        "/api/v1/payroll/compositions/",
        "/api/v1/payroll/compositions/{comp_id}",
        "/api/v1/payroll/compositions/{comp_id}/versions",
        "/api/v1/payroll/compositions/{comp_id}/versions/",
        "/api/v1/payroll/compositions/{comp_id}/versions/{version_id}",
        "/api/v1/payroll/compositions/{comp_id}/revisions/",
        "/api/v1/payroll/compositions/{comp_id}/revisions/{revision_id}",
        "/api/v1/payroll/workday-params/",
        "/api/v1/payroll/workday-params/{param_id}",
        "/api/v1/payroll/workday-params/{param_id}/revisions/",
        "/api/v1/payroll/workday-params/{param_id}/revisions/{revision_id}",
        "/api/v1/payroll/global-params/",
        "/api/v1/payroll/global-params/{param_id}",
        "/api/v1/payroll/global-params/{param_id}/revisions/",
        "/api/v1/payroll/global-params/{param_id}/revisions/{revision_id}",
        "/api/v1/payroll/calc-schemes/",
        "/api/v1/payroll/calc-schemes/{scheme_id}",
        "/api/v1/payroll/calc-schemes/{scheme_id}/formulas/",
        "/api/v1/payroll/calc-schemes/{scheme_id}/revisions/",
        "/api/v1/payroll/calc-schemes/{scheme_id}/revisions/{revision_id}",
        "/api/v1/payroll/field-defs/",
        "/api/v1/payroll/field-defs/{field_def_id}",
        "/api/v1/payroll/field-defs/{field_def_id}/revisions/",
        "/api/v1/payroll/field-defs/{field_def_id}/revisions/{revision_id}",
        "/api/v1/payroll/position-configs/",
        "/api/v1/payroll/position-configs/{position_id}",
        "/api/v1/payroll/position-configs/{position_id}/revisions/",
        "/api/v1/payroll/position-configs/{position_id}/revisions/{revision_id}",
        "/api/v1/payroll/imports/preview",
        "/api/v1/payroll/imports/template",
        "/api/v1/payroll/imports/mapping-template",
        "/api/v1/payroll/imports/",
        "/api/v1/payroll/imports/{batch_id}",
        "/api/v1/payroll/imports/{batch_id}/rows",
        "/api/v1/payroll/imports/{batch_id}/commit",
        "/api/v1/payroll/imports/{batch_id}/discard",
        "/api/v1/payroll/months/{month}/inputs/",
        "/api/v1/payroll/months/{month}/inputs/{employee_id}",
        "/api/v1/payroll/months/",
        "/api/v1/payroll/months/{month}",
        "/api/v1/payroll/months/{month}/checklist",
        "/api/v1/payroll/months/{month}/calculate",
        "/api/v1/payroll/months/{month}/confirm",
        "/api/v1/payroll/months/{month}/unconfirm",
        "/api/v1/payroll/months/{month}/pay",
        "/api/v1/payroll/months/{month}/unlock",
        "/api/v1/payroll/months/{month}/calc-runs/",
        "/api/v1/payroll/months/{month}/snapshots/",
        "/api/v1/payroll/months/{month}/events/",
        "/api/v1/payroll/months/recalculate-all",
        "/api/v1/payroll/calc-runs/{calc_run_id}",
        "/api/v1/payroll/snapshots/{snapshot_id}",
        "/api/v1/payroll/results/",
        "/api/v1/payroll/results/{employee_id}",
        "/api/v1/payroll/results/export.xlsx",
        "/api/v1/payroll/payslips/{employee_id}",
        "/api/v1/payroll/reports/department-summary/",
        "/api/v1/payroll/reports/department-summary/export.xlsx",
        "/api/v1/payroll/cost-stats/",
        "/api/v1/payroll/cost-stats/employees/",
        "/api/v1/payroll/exports/",
        "/api/v1/payroll/exports/{job_id}",
        "/api/v1/payroll/exports/{job_id}/download",
    }
