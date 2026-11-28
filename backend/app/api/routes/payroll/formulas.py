import uuid
from typing import Any

from fastapi import APIRouter, Depends

from app.api.deps import SessionDep, payroll_access
from app.core.errors import ErrorResponse
from app.schemas_payroll.formulas import (
    FormulaCatalogPublic,
    FormulaTrialPublic,
    FormulaTrialRequest,
    FormulaValidateRequest,
    FormulaValidationPublic,
)
from app.services.payroll import formulas as formula_service

router = APIRouter(
    prefix="/payroll/formulas",
    tags=["payroll-formulas"],
    dependencies=[Depends(payroll_access)],
)

ERROR_RESPONSES: dict[int | str, dict[str, Any]] = {
    404: {"model": ErrorResponse},
    409: {"model": ErrorResponse},
    422: {"model": ErrorResponse},
}


@router.get(
    "/catalog",
    response_model=FormulaCatalogPublic,
    responses=ERROR_RESPONSES,
)
def read_formula_catalog(
    session: SessionDep,
    company_id: uuid.UUID,
) -> Any:
    """Return the engine version, function whitelist, parameters, and fields."""
    return formula_service.get_catalog(session, company_id=company_id)


@router.post(
    "/validate",
    response_model=FormulaValidationPublic,
    responses=ERROR_RESPONSES,
)
def validate_formula(
    session: SessionDep,
    request: FormulaValidateRequest,
) -> Any:
    """Validate a draft formula without writing anything."""
    return formula_service.validate_formula(
        session,
        field_key=request.field_key,
        formula=request.formula,
        calc_scheme_id=request.calc_scheme_id,
    )


@router.post(
    "/trial",
    response_model=FormulaTrialPublic,
    responses=ERROR_RESPONSES,
)
def trial_formula(
    session: SessionDep,
    request: FormulaTrialRequest,
) -> Any:
    """Evaluate a field graph against an employee/month or the synthetic sample."""
    return formula_service.trial_formula(session, request=request)
