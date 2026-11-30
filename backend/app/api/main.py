from fastapi import APIRouter

from app.api.routes import (
    companies,
    cost_centers,
    departments,
    employees,
    login,
    positions,
    private,
    users,
    utils,
)
from app.api.routes.attendance import (
    adjustments,
    exports,
    holidays,
    imports,
    months,
    results,
    roster,
    rules,
    schedule_plans,
    shifts,
)
from app.api.routes.payroll import calc_schemes as payroll_calc_schemes
from app.api.routes.payroll import compositions as payroll_compositions
from app.api.routes.payroll import cost_stats as payroll_cost_stats
from app.api.routes.payroll import exports as payroll_exports
from app.api.routes.payroll import field_defs as payroll_field_defs
from app.api.routes.payroll import formulas as payroll_formulas
from app.api.routes.payroll import global_params as payroll_global_params
from app.api.routes.payroll import imports as payroll_imports
from app.api.routes.payroll import inputs as payroll_inputs
from app.api.routes.payroll import months as payroll_months
from app.api.routes.payroll import payslips as payroll_payslips
from app.api.routes.payroll import position_configs as payroll_position_configs
from app.api.routes.payroll import reports as payroll_reports
from app.api.routes.payroll import results as payroll_results
from app.api.routes.payroll import workday_params as payroll_workday_params
from app.core.config import settings

api_router = APIRouter()
api_router.include_router(login.router)
api_router.include_router(users.router)
api_router.include_router(companies.router)
api_router.include_router(departments.router)
api_router.include_router(positions.router)
api_router.include_router(cost_centers.router)
api_router.include_router(employees.router)
api_router.include_router(shifts.router)
api_router.include_router(rules.router)
api_router.include_router(holidays.router)
api_router.include_router(months.router)
api_router.include_router(months.calc_run_router)
api_router.include_router(months.snapshot_router)
api_router.include_router(results.router)
api_router.include_router(adjustments.router)
api_router.include_router(schedule_plans.router)
api_router.include_router(roster.roster_router)
api_router.include_router(roster.entries_router)
api_router.include_router(imports.router)
api_router.include_router(exports.router)
api_router.include_router(payroll_formulas.router)
api_router.include_router(payroll_compositions.router)
api_router.include_router(payroll_calc_schemes.router)
api_router.include_router(payroll_field_defs.router)
api_router.include_router(payroll_workday_params.router)
api_router.include_router(payroll_global_params.router)
api_router.include_router(payroll_position_configs.router)
api_router.include_router(payroll_imports.router)
api_router.include_router(payroll_inputs.router)
api_router.include_router(payroll_months.router)
api_router.include_router(payroll_results.router)
api_router.include_router(payroll_payslips.router)
api_router.include_router(payroll_reports.router)
api_router.include_router(payroll_cost_stats.router)
api_router.include_router(payroll_exports.router)
api_router.include_router(utils.router)


if settings.FASTAPI_ENV == "development":
    api_router.include_router(private.router)
