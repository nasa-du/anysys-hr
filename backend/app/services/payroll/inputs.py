"""Manual monthly payroll input (spec 7.9 and 12.3.9).

Manual entry writes the same current-state rows as an import. Validation is
the import contract with top-level field errors, every successful write
increments ``input_version``, a cleared value writes 0, and confirmed or paid
months are blocked.
"""

import uuid
from datetime import date
from decimal import Decimal

from sqlalchemy import ColumnElement, func, or_
from sqlmodel import Session, col, select

from app.core.errors import DomainError
from app.enums import PayrollInputSource, SalaryFieldCalcMode
from app.models import (
    Department,
    Employee,
    PayrollInputValue,
    PayrollMonth,
    PayrollMonthInput,
    Position,
    SalaryFieldDef,
    User,
    get_datetime_utc,
)
from app.schemas_payroll.inputs import (
    InputFieldMetaPublic,
    PayrollInputEmployeePublic,
    PayrollInputFieldPublic,
    PayrollInputPublic,
    PayrollInputRowPublic,
    PayrollInputsPublic,
    PayrollInputUpdate,
    PayrollInputWarningPublic,
)
from app.services.common import paginate
from app.services.companies import get_company_or_404
from app.services.departments import descendant_department_ids
from app.services.payroll import import_columns, input_values, month_state
from app.services.payroll.common import amount_text, user_display_name
from app.services.payroll.errors import (
    PayrollErrorCode,
)
from app.services.payroll.formula.catalog import (
    ATTENDANCE_FIELD_KEYS,
    field_format,
)

EMPLOYEE_NOT_FOUND_MESSAGE = "员工不存在"
DEPARTMENT_NOT_FOUND_MESSAGE = "部门不存在"
POSITION_NOT_FOUND_MESSAGE = "岗位不存在"
FIELD_NOT_IMPORTABLE_MESSAGE = "该字段不是可导入字段"
EMPLOYEE_OUT_OF_SCOPE_MESSAGE = "员工不在本月薪资范围内"
DEFAULT_VALUE = "0.00"


def _employee_for_company(
    session: Session, *, employee_id: uuid.UUID, company_id: uuid.UUID
) -> Employee:
    employee = session.exec(
        select(Employee)
        .join(Department, col(Employee.dept_id) == col(Department.id))
        .where(
            col(Employee.id) == employee_id,
            col(Department.company_id) == company_id,
        )
    ).first()
    if employee is None:
        raise DomainError(PayrollErrorCode.NOT_FOUND, EMPLOYEE_NOT_FOUND_MESSAGE)
    return employee


def _importable_fields(session: Session) -> list[SalaryFieldDef]:
    return list(
        session.exec(
            select(SalaryFieldDef)
            .where(
                col(SalaryFieldDef.calc_mode) == SalaryFieldCalcMode.IMPORT,
                col(SalaryFieldDef.is_active).is_(True),
                col(SalaryFieldDef.field_key).not_in(ATTENDANCE_FIELD_KEYS),
            )
            .order_by(
                col(SalaryFieldDef.display_order).asc(),
                col(SalaryFieldDef.field_key).asc(),
            )
        ).all()
    )


def _field_meta(field: SalaryFieldDef) -> InputFieldMetaPublic:
    return InputFieldMetaPublic(
        field_key=field.field_key,
        label=field.label,
        category=field.category,
        display_order=field.display_order,
        format=field_format(field.field_key, field.category),
    )


def _employee_public(
    employee: Employee,
    departments: dict[uuid.UUID, Department],
    positions: dict[uuid.UUID, Position],
) -> PayrollInputEmployeePublic:
    department = departments[employee.dept_id]
    position = positions[employee.position_id]
    return PayrollInputEmployeePublic(
        employee_id=employee.id,
        employee_no=employee.employee_no,
        employee_name=employee.name,
        dept_id=department.id,
        dept_name=department.dept_name,
        position_id=position.id,
        position_name=position.position_name,
    )


def _load_display(
    session: Session, employees: list[Employee]
) -> tuple[dict[uuid.UUID, Department], dict[uuid.UUID, Position]]:
    department_ids = {employee.dept_id for employee in employees}
    position_ids = {employee.position_id for employee in employees}
    departments = {
        department.id: department
        for department in session.exec(
            select(Department).where(col(Department.id).in_(department_ids))
        ).all()
    }
    positions = {
        position.id: position
        for position in session.exec(
            select(Position).where(col(Position.id).in_(position_ids))
        ).all()
    }
    return departments, positions


def list_inputs(
    session: Session,
    *,
    company_id: uuid.UUID,
    month: date,
    dept_id: uuid.UUID | None,
    position_id: uuid.UUID | None,
    keyword: str | None,
    skip: int,
    limit: int,
) -> PayrollInputsPublic:
    """List in-scope employees with their current importable values."""
    get_company_or_404(session, company_id)
    month_row = month_state.existing_month(session, company_id, month)
    fields = _importable_fields(session)
    start, end = import_columns.month_bounds(month)

    filters: list[ColumnElement[bool]] = [
        col(Department.company_id) == company_id,
        col(Employee.hire_date) <= end,
        (col(Employee.resign_date).is_(None)) | (col(Employee.resign_date) >= start),
    ]
    if dept_id is not None:
        department = session.get(Department, dept_id)
        if department is None or department.company_id != company_id:
            raise DomainError(PayrollErrorCode.NOT_FOUND, DEPARTMENT_NOT_FOUND_MESSAGE)
        filters.append(
            col(Employee.dept_id).in_(descendant_department_ids(session, department))
        )
    if position_id is not None:
        position = session.get(Position, position_id)
        if position is None or position.company_id != company_id:
            raise DomainError(PayrollErrorCode.NOT_FOUND, POSITION_NOT_FOUND_MESSAGE)
        filters.append(col(Employee.position_id) == position_id)
    normalized_keyword = keyword.strip() if keyword else ""
    if normalized_keyword:
        pattern = f"%{normalized_keyword}%"
        filters.append(
            or_(
                col(Employee.employee_no).ilike(pattern),
                col(Employee.name).ilike(pattern),
            )
        )

    statement = (
        select(Employee)
        .join(Department, col(Employee.dept_id) == col(Department.id))
        .where(*filters)
        .order_by(col(Employee.employee_no).asc())
    )
    count_statement = (
        select(func.count())
        .select_from(Employee)
        .join(Department, col(Employee.dept_id) == col(Department.id))
        .where(*filters)
    )
    employees, count = paginate(
        session, statement, count_statement, skip=skip, limit=limit
    )
    departments, positions = _load_display(session, employees)
    stored = (
        input_values.values_by_employee(session, month_row.id)
        if month_row is not None
        else {}
    )
    data: list[PayrollInputRowPublic] = []
    for employee in employees:
        employee_values = stored.get(employee.id, {})
        values = {
            field.field_key: (
                amount_text(employee_values[field.field_key].value)
                if field.field_key in employee_values
                else DEFAULT_VALUE
            )
            for field in fields
        }
        display = _employee_public(employee, departments, positions)
        data.append(PayrollInputRowPublic(**display.model_dump(), values=values))
    return PayrollInputsPublic(
        month=month.strftime("%Y-%m"),
        input_version=month_row.input_version if month_row is not None else 0,
        fields=[_field_meta(field) for field in fields],
        data=data,
        count=count,
    )


def get_input(
    session: Session,
    *,
    company_id: uuid.UUID,
    month: date,
    employee_id: uuid.UUID,
) -> PayrollInputPublic:
    """Return one employee's importable fields and current values."""
    get_company_or_404(session, company_id)
    employee = _employee_for_company(
        session, employee_id=employee_id, company_id=company_id
    )
    _ensure_in_scope(employee, month)
    month_row = month_state.existing_month(session, company_id, month)
    fields = _importable_fields(session)
    stored = _values_for_employee(session, month_row, employee.id)
    departments, positions = _load_display(session, [employee])
    return _input_public(
        employee=employee,
        month=month,
        month_row=month_row,
        fields=fields,
        stored=stored,
        departments=departments,
        positions=positions,
        warnings=[],
    )


def _values_for_employee(
    session: Session,
    month_row: PayrollMonth | None,
    employee_id: uuid.UUID,
) -> dict[str, PayrollInputValue]:
    if month_row is None:
        return {}
    return input_values.values_for_employee(session, month_row.id, employee_id)


def _input_public(
    *,
    employee: Employee,
    month: date,
    month_row: PayrollMonth | None,
    fields: list[SalaryFieldDef],
    stored: dict[str, PayrollInputValue],
    departments: dict[uuid.UUID, Department],
    positions: dict[uuid.UUID, Position],
    warnings: list[PayrollInputWarningPublic],
) -> PayrollInputPublic:
    display = _employee_public(employee, departments, positions)
    field_rows: list[PayrollInputFieldPublic] = []
    for field in fields:
        value = stored.get(field.field_key)
        field_rows.append(
            PayrollInputFieldPublic(
                **_field_meta(field).model_dump(),
                value=amount_text(value.value) if value is not None else DEFAULT_VALUE,
                source=value.source if value is not None else None,
                source_batch_id=value.source_batch_id if value is not None else None,
                updated_by_name=value.updated_by_name if value is not None else None,
                updated_at=value.updated_at if value is not None else None,
            )
        )
    return PayrollInputPublic(
        employee=display,
        month=month.strftime("%Y-%m"),
        input_version=month_row.input_version if month_row is not None else 0,
        fields=field_rows,
        warnings=warnings,
    )


def _ensure_in_scope(employee: Employee, month: date) -> None:
    if not import_columns.employee_in_scope(employee, month):
        raise DomainError(
            PayrollErrorCode.EMPLOYEE_OUT_OF_SCOPE, EMPLOYEE_OUT_OF_SCOPE_MESSAGE
        )


def put_input(
    session: Session,
    *,
    company_id: uuid.UUID,
    month: date,
    employee_id: uuid.UUID,
    payload: PayrollInputUpdate,
    actor: User,
) -> PayrollInputPublic:
    """Write manual values; every successful write increments input_version."""
    get_company_or_404(session, company_id)
    employee = _employee_for_company(
        session, employee_id=employee_id, company_id=company_id
    )
    # Pre-check before any month row is created; re-check under the month lock
    # below in case the employee's dates change while this request waits.
    _ensure_in_scope(employee, month)
    fields = {field.field_key: field for field in _importable_fields(session)}

    prepared: list[tuple[SalaryFieldDef, Decimal]] = []
    warnings: list[PayrollInputWarningPublic] = []
    for item in payload.values:
        field = fields.get(item.field_key)
        if field is None:
            raise DomainError(
                PayrollErrorCode.FIELD_NOT_IMPORTABLE,
                FIELD_NOT_IMPORTABLE_MESSAGE,
                field_errors={item.field_key: FIELD_NOT_IMPORTABLE_MESSAGE},
            )
        raw = "" if item.value is None else str(item.value)
        try:
            parsed = import_columns.parse_amount(raw, category=field.category)
        except import_columns.ImportValueError as error:
            raise DomainError(
                error.code,
                error.message,
                field_errors={item.field_key: error.message},
            ) from error
        prepared.append((field, parsed.value))
        for warning_code in parsed.warnings:
            warnings.append(
                PayrollInputWarningPublic(
                    field_key=item.field_key,
                    code=warning_code.value,
                    message=f"「{field.label}」已按扣款转为负数",
                )
            )

    now = get_datetime_utc()
    try:
        with month_state.calculation_lock(session, company_id, month):
            month_row = month_state.get_or_create_month(session, company_id, month)
            month_state.ensure_month_editable(month_row)
            _ensure_in_scope(employee, month)

            input_row = session.exec(
                select(PayrollMonthInput)
                .where(
                    col(PayrollMonthInput.payroll_month_id) == month_row.id,
                    col(PayrollMonthInput.employee_id) == employee.id,
                )
                .with_for_update()
            ).first()
            if input_row is None:
                input_row = PayrollMonthInput(
                    payroll_month_id=month_row.id,
                    employee_id=employee.id,
                    created_at=now,
                    updated_at=now,
                )
                session.add(input_row)
                session.flush()
            else:
                input_row.updated_at = now
                session.add(input_row)

            existing = _values_for_employee(session, month_row, employee.id)
            for field, value in prepared:
                current = existing.get(field.field_key)
                if current is None:
                    session.add(
                        PayrollInputValue(
                            input_id=input_row.id,
                            field_def_id=field.id,
                            value=value,
                            source=PayrollInputSource.MANUAL,
                            source_batch_id=None,
                            updated_by=actor.id,
                            updated_by_name=user_display_name(actor),
                            updated_at=now,
                        )
                    )
                else:
                    current.value = value
                    current.source = PayrollInputSource.MANUAL
                    current.source_batch_id = None
                    current.updated_by = actor.id
                    current.updated_by_name = user_display_name(actor)
                    current.updated_at = now
                    session.add(current)
            month_row.input_version += 1
            month_row.updated_at = now
            session.add(month_row)
            session.commit()
    except DomainError:
        session.rollback()
        raise
    session.refresh(month_row)

    stored = _values_for_employee(session, month_row, employee.id)
    departments, positions = _load_display(session, [employee])
    return _input_public(
        employee=employee,
        month=month,
        month_row=month_row,
        fields=list(fields.values()),
        stored=stored,
        departments=departments,
        positions=positions,
        warnings=warnings,
    )
