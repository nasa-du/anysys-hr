"""Position payroll assemblies: one active configuration triple per position.

Every company position is listed through a left join, so unconfigured
positions stay visible with their payroll-affected headcount and null
references (spec 4.7, 5.5, and 12.3.4). An assembly is the only payroll
configuration entity without an ``is_active`` flag: it exists or it does not.
Saving validates that all three references belong to the position's company
and are active, appends one aggregate revision keyed by ``position_id``, and
marks affected eligible current months ``config_stale``.
"""

import uuid
from typing import Any, NamedTuple

from sqlalchemy import ColumnElement, func, or_
from sqlmodel import Session, col, select

from app.core.errors import DomainError
from app.enums import PayrollConfigEntityType
from app.models import (
    CalcScheme,
    CompensationComposition,
    Employee,
    Message,
    Position,
    PositionPayrollConfig,
    User,
    WorkdayParam,
    get_datetime_utc,
)
from app.schemas_payroll.config import ConfigRevisionPublic, ConfigRevisionsPublic
from app.schemas_payroll.position_configs import (
    PositionConfigPublic,
    PositionConfigReferencePublic,
    PositionConfigsPublic,
    PositionConfigUpsert,
)
from app.services.common import paginate
from app.services.companies import get_company_or_404
from app.services.payroll import config_staleness, revisions
from app.services.payroll.errors import PayrollErrorCode

NOT_FOUND_MESSAGE = "岗位不存在"
ASSEMBLY_NOT_FOUND_MESSAGE = "岗位薪资装配不存在"

ENTITY_TYPE = PayrollConfigEntityType.POSITION_PAYROLL_CONFIG


class _ReferenceSpec(NamedTuple):
    field: str
    model: type[Any]
    not_found_message: str
    cross_company_message: str
    inactive_message: str


REFERENCE_SPECS: tuple[_ReferenceSpec, ...] = (
    _ReferenceSpec(
        "comp_id",
        CompensationComposition,
        "薪资构成不存在",
        "薪资构成必须属于同一公司",
        "薪资构成已停用",
    ),
    _ReferenceSpec(
        "calc_scheme_id",
        CalcScheme,
        "计算方案不存在",
        "计算方案必须属于同一公司",
        "计算方案已停用",
    ),
    _ReferenceSpec(
        "workday_param_id",
        WorkdayParam,
        "工作日参数不存在",
        "工作日参数必须属于同一公司",
        "工作日参数已停用",
    ),
)


def _not_found(message: str = NOT_FOUND_MESSAGE) -> DomainError:
    return DomainError(PayrollErrorCode.NOT_FOUND, message)


def _get_position_or_404(session: Session, position_id: uuid.UUID) -> Position:
    position = session.get(Position, position_id)
    if position is None:
        raise _not_found()
    return position


def _lock_position(session: Session, position_id: uuid.UUID) -> Position:
    """Lock the position so concurrent saves serialise their revision numbers."""
    position = session.exec(
        select(Position).where(Position.id == position_id).with_for_update()
    ).first()
    if position is None:
        raise _not_found()
    return position


def _assembly_for_position(
    session: Session, position_id: uuid.UUID, *, lock: bool = False
) -> PositionPayrollConfig | None:
    statement = select(PositionPayrollConfig).where(
        PositionPayrollConfig.position_id == position_id
    )
    if lock:
        statement = statement.with_for_update()
    return session.exec(statement).first()


def _assemblies_for_positions(
    session: Session, position_ids: list[uuid.UUID]
) -> dict[uuid.UUID, PositionPayrollConfig]:
    """Batch-load the assemblies for one page of positions."""
    if not position_ids:
        return {}
    rows = session.exec(
        select(PositionPayrollConfig).where(
            col(PositionPayrollConfig.position_id).in_(position_ids)
        )
    ).all()
    return {row.position_id: row for row in rows}


def _employee_counts(
    session: Session, position_ids: list[uuid.UUID]
) -> dict[uuid.UUID, int]:
    """Count every employee in the position; scope is month-based at calc time.

    Resigned employees stay in scope through their resignation month, so they
    are included here (spec 7.6 and 14.2).
    """
    if not position_ids:
        return {}
    rows = session.exec(
        select(col(Employee.position_id), func.count())
        .where(col(Employee.position_id).in_(position_ids))
        .group_by(col(Employee.position_id))
    ).all()
    return dict(rows)


def _reference(
    reference_id: uuid.UUID,
    code: str,
    name: str,
    is_active: bool,
) -> PositionConfigReferencePublic:
    return PositionConfigReferencePublic(
        id=reference_id,
        code=code,
        name=name,
        is_active=is_active,
    )


class _ReferenceSummaries:
    """Batch-loaded summaries for the three assembly reference kinds."""

    def __init__(
        self,
        session: Session,
        assemblies: list[PositionPayrollConfig],
    ) -> None:
        comp_ids = {assembly.comp_id for assembly in assemblies}
        scheme_ids = {assembly.calc_scheme_id for assembly in assemblies}
        workday_ids = {assembly.workday_param_id for assembly in assemblies}

        self.compositions = {
            row.id: row
            for row in session.exec(
                select(CompensationComposition).where(
                    col(CompensationComposition.id).in_(comp_ids)
                )
            ).all()
        }
        self.schemes = {
            row.id: row
            for row in session.exec(
                select(CalcScheme).where(col(CalcScheme.id).in_(scheme_ids))
            ).all()
        }
        self.workdays = {
            row.id: row
            for row in session.exec(
                select(WorkdayParam).where(col(WorkdayParam.id).in_(workday_ids))
            ).all()
        }

    def composition(
        self, assembly: PositionPayrollConfig
    ) -> PositionConfigReferencePublic | None:
        composition = self.compositions.get(assembly.comp_id)
        if composition is None:
            return None
        return _reference(
            composition.id,
            composition.comp_code,
            composition.comp_name,
            composition.is_active,
        )

    def calc_scheme(
        self, assembly: PositionPayrollConfig
    ) -> PositionConfigReferencePublic | None:
        scheme = self.schemes.get(assembly.calc_scheme_id)
        if scheme is None:
            return None
        return _reference(
            scheme.id, scheme.calc_code, scheme.calc_name, scheme.is_active
        )

    def workday_param(
        self, assembly: PositionPayrollConfig
    ) -> PositionConfigReferencePublic | None:
        workday = self.workdays.get(assembly.workday_param_id)
        if workday is None:
            return None
        return _reference(
            workday.id,
            workday.workday_code,
            workday.workday_name,
            workday.is_active,
        )


def _position_fields(position: Position, employee_count: int) -> dict[str, Any]:
    """The position columns every response row carries."""
    return {
        "position_id": position.id,
        "position_code": position.position_code,
        "position_name": position.position_name,
        "company_id": position.company_id,
        "position_is_active": position.is_active,
        "employee_count": employee_count,
    }


def _public_many(
    session: Session,
    rows: list[tuple[Position, PositionPayrollConfig | None]],
) -> list[PositionConfigPublic]:
    if not rows:
        return []
    position_ids = [position.id for position, _ in rows]
    assemblies = [
        assembly for _, assembly in rows if assembly is not None
    ]
    employee_counts = _employee_counts(session, position_ids)
    references = _ReferenceSummaries(session, assemblies)
    revision_numbers = revisions.latest_revision_numbers(
        session, entity_type=ENTITY_TYPE, entity_ids=position_ids
    )

    result: list[PositionConfigPublic] = []
    for position, assembly in rows:
        fields = _position_fields(
            position, employee_counts.get(position.id, 0)
        )
        revision_no = revision_numbers.get(position.id, 0)
        if assembly is None:
            result.append(
                PositionConfigPublic(
                    **fields,
                    configured=False,
                    revision_no=revision_no,
                )
            )
            continue
        result.append(
            PositionConfigPublic(
                **fields,
                configured=True,
                composition=references.composition(assembly),
                calc_scheme=references.calc_scheme(assembly),
                workday_param=references.workday_param(assembly),
                note=assembly.note,
                revision_no=revision_no,
                created_at=assembly.created_at,
                updated_at=assembly.updated_at,
            )
        )
    return result


def list_position_configs(
    session: Session,
    *,
    company_id: uuid.UUID,
    keyword: str | None,
    configured: bool | None,
    position_is_active: bool | None,
    skip: int,
    limit: int,
) -> PositionConfigsPublic:
    """List every company position left-joined with its assembly."""
    get_company_or_404(session, company_id)

    filters: list[ColumnElement[bool]] = [col(Position.company_id) == company_id]
    normalized_keyword = keyword.strip() if keyword else ""
    if normalized_keyword:
        pattern = f"%{normalized_keyword}%"
        filters.append(
            or_(
                col(Position.position_code).ilike(pattern),
                col(Position.position_name).ilike(pattern),
            )
        )
    if position_is_active is not None:
        filters.append(col(Position.is_active) == position_is_active)
    if configured is True:
        filters.append(col(PositionPayrollConfig.id).is_not(None))
    elif configured is False:
        filters.append(col(PositionPayrollConfig.id).is_(None))

    join = col(PositionPayrollConfig.position_id) == col(Position.id)
    statement = (
        select(Position)
        .outerjoin(PositionPayrollConfig, join)
        .where(*filters)
        .order_by(col(Position.position_code).asc())
    )
    count_statement = (
        select(func.count())
        .select_from(Position)
        .outerjoin(PositionPayrollConfig, join)
        .where(*filters)
    )

    positions, count = paginate(
        session, statement, count_statement, skip=skip, limit=limit
    )
    assemblies = _assemblies_for_positions(
        session, [position.id for position in positions]
    )
    return PositionConfigsPublic(
        data=_public_many(
            session,
            [(position, assemblies.get(position.id)) for position in positions],
        ),
        count=count,
    )


def get_position_config(
    session: Session, position_id: uuid.UUID
) -> PositionConfigPublic:
    """Return one position's assembly, or ``configured = false``."""
    position = _get_position_or_404(session, position_id)
    assembly = _assembly_for_position(session, position_id)
    return _public_many(session, [(position, assembly)])[0]


def _validate_reference(
    session: Session,
    spec: _ReferenceSpec,
    reference_id: uuid.UUID,
    *,
    company_id: uuid.UUID,
) -> None:
    """Require an active reference that belongs to the position's company."""
    reference = session.get(spec.model, reference_id)
    if reference is None:
        raise DomainError(
            PayrollErrorCode.INVALID_REFERENCE,
            spec.not_found_message,
            field_errors={spec.field: spec.not_found_message},
        )
    if reference.company_id != company_id:
        raise DomainError(
            PayrollErrorCode.CROSS_COMPANY,
            spec.cross_company_message,
            field_errors={spec.field: spec.cross_company_message},
        )
    if not reference.is_active:
        raise DomainError(
            PayrollErrorCode.INACTIVE_REFERENCE,
            spec.inactive_message,
            field_errors={spec.field: spec.inactive_message},
        )


def _validate_references(
    session: Session,
    payload: PositionConfigUpsert,
    position: Position,
) -> None:
    for spec in REFERENCE_SPECS:
        _validate_reference(
            session,
            spec,
            getattr(payload, spec.field),
            company_id=position.company_id,
        )


def _snapshot(
    position: Position, assembly: PositionPayrollConfig
) -> dict[str, Any]:
    """The complete assembly aggregate stored on every revision."""
    return {
        "position_id": str(position.id),
        "company_id": str(position.company_id),
        "comp_id": str(assembly.comp_id),
        "calc_scheme_id": str(assembly.calc_scheme_id),
        "workday_param_id": str(assembly.workday_param_id),
        "note": assembly.note,
    }


def upsert_position_config(
    session: Session,
    position_id: uuid.UUID,
    payload: PositionConfigUpsert,
    *,
    actor: User,
) -> PositionConfigPublic:
    """Create or replace the assembly, guarded by ``base_revision_no``."""
    position = _lock_position(session, position_id)
    assembly = _assembly_for_position(session, position_id, lock=True)
    revision_no = revisions.current_revision_no(
        session, entity_type=ENTITY_TYPE, entity_id=position.id
    )
    if assembly is None:
        # ``0`` means create; historical revisions from a deleted assembly do
        # not participate in optimistic locking because there is nothing to
        # overwrite. Any other base means the caller holds a stale view.
        if payload.base_revision_no != 0:
            raise revisions.revision_conflict_error()
    elif payload.base_revision_no != revision_no:
        raise revisions.revision_conflict_error()

    _validate_references(session, payload, position)

    references_changed = False
    if assembly is None:
        assembly = PositionPayrollConfig(
            position_id=position.id,
            comp_id=payload.comp_id,
            calc_scheme_id=payload.calc_scheme_id,
            workday_param_id=payload.workday_param_id,
            note=payload.note,
        )
        session.add(assembly)
        references_changed = True
    else:
        references_changed = (
            assembly.comp_id != payload.comp_id
            or assembly.calc_scheme_id != payload.calc_scheme_id
            or assembly.workday_param_id != payload.workday_param_id
        )
        note_changed = assembly.note != payload.note
        if not references_changed and not note_changed:
            session.commit()
            return _public_many(session, [(position, assembly)])[0]
        assembly.comp_id = payload.comp_id
        assembly.calc_scheme_id = payload.calc_scheme_id
        assembly.workday_param_id = payload.workday_param_id
        assembly.note = payload.note
        assembly.updated_at = get_datetime_utc()
        session.add(assembly)

    session.flush()
    revisions.append_revision(
        session,
        entity_type=ENTITY_TYPE,
        entity_id=position.id,
        snapshot=_snapshot(position, assembly),
        change_note=payload.change_note,
        actor=actor,
    )
    if references_changed:
        config_staleness.mark_position_config_months_stale(
            session,
            company_id=position.company_id,
            position_id=position.id,
        )
    session.commit()
    session.refresh(assembly)
    return _public_many(session, [(position, assembly)])[0]


def delete_position_config(session: Session, position_id: uuid.UUID) -> Message:
    """Remove the assembly only; revisions and payroll history remain."""
    position = _lock_position(session, position_id)
    assembly = _assembly_for_position(session, position_id, lock=True)
    if assembly is None:
        raise _not_found(ASSEMBLY_NOT_FOUND_MESSAGE)

    session.delete(assembly)
    config_staleness.mark_position_config_months_stale(
        session,
        company_id=position.company_id,
        position_id=position.id,
    )
    session.commit()
    return Message(message="岗位薪资装配已删除")


def list_position_config_revisions(
    session: Session, position_id: uuid.UUID, *, skip: int, limit: int
) -> ConfigRevisionsPublic:
    """List one position's assembly revisions newest first."""
    _get_position_or_404(session, position_id)
    return revisions.list_revisions(
        session,
        entity_type=ENTITY_TYPE,
        entity_id=position_id,
        skip=skip,
        limit=limit,
    )


def get_position_config_revision(
    session: Session, position_id: uuid.UUID, revision_id: uuid.UUID
) -> ConfigRevisionPublic:
    """Return one assembly revision, scoped to its position."""
    _get_position_or_404(session, position_id)
    return revisions.get_revision_or_404(
        session,
        entity_type=ENTITY_TYPE,
        entity_id=position_id,
        revision_id=revision_id,
    )
