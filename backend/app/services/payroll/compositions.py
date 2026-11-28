"""Compensation composition identity, immutable amount versions, and revisions.

A composition is a stable company-scoped identity. Amount edits append a new
immutable version; metadata edits append a configuration revision. Positions
reference the identity, so the highest version is current at calculation time.
Deactivation is blocked while any position assembly references the identity and
there is no hard delete.
"""

import uuid
from typing import Any

from sqlalchemy import ColumnElement, and_, func, or_
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, col, select

from app.core.errors import Blocker, DomainError
from app.enums import PayrollConfigEntityType
from app.models import (
    CompensationComposition,
    CompensationCompositionVersion,
    PayrollConfigRevision,
    Position,
    PositionPayrollConfig,
    User,
    get_datetime_utc,
)
from app.schemas_payroll.config import (
    COMPOSITION_AMOUNT_KEYS,
    CompositionCreate,
    CompositionPositionPublic,
    CompositionPublic,
    CompositionsPublic,
    CompositionUpdate,
    CompositionVersionCreate,
    CompositionVersionPublic,
    CompositionVersionsPublic,
    ConfigRevisionPublic,
    ConfigRevisionsPublic,
)
from app.services.common import (
    PAYROLL_MAX_BLOCKERS,
    BlockerQuery,
    collect_blockers,
    paginate,
)
from app.services.companies import get_company_or_404
from app.services.payroll import config_staleness, revisions
from app.services.payroll.common import user_display_name
from app.services.payroll.errors import PayrollErrorCode

NOT_FOUND_MESSAGE = "薪资构成不存在"
DUPLICATE_CODE_MESSAGE = "薪资构成编码已存在"
REVISION_CONFLICT_MESSAGE = "配置已被他人修改，请刷新后重试"
VERSION_CONFLICT_MESSAGE = "薪资构成已有新版本，请刷新后重试"
MISSING_VERSION_MESSAGE = "薪资构成缺少金额版本"
DEACTIVATE_FIELD_MESSAGE = "仍有岗位引用该薪资构成"

ENTITY_TYPE = PayrollConfigEntityType.COMPENSATION_COMPOSITION


def _duplicate_code_error() -> DomainError:
    return DomainError(
        PayrollErrorCode.DUPLICATE_CODE,
        DUPLICATE_CODE_MESSAGE,
        field_errors={"comp_code": DUPLICATE_CODE_MESSAGE},
    )


def _revision_conflict() -> DomainError:
    return DomainError(
        PayrollErrorCode.CONFIG_REVISION_CONFLICT,
        REVISION_CONFLICT_MESSAGE,
        field_errors={"base_revision_no": REVISION_CONFLICT_MESSAGE},
    )


def _version_conflict() -> DomainError:
    return DomainError(
        PayrollErrorCode.COMPOSITION_VERSION_CONFLICT,
        VERSION_CONFLICT_MESSAGE,
        field_errors={"base_version_no": VERSION_CONFLICT_MESSAGE},
    )


def _get_composition_or_404(
    session: Session, comp_id: uuid.UUID
) -> CompensationComposition:
    composition = session.get(CompensationComposition, comp_id)
    if composition is None:
        raise DomainError(PayrollErrorCode.NOT_FOUND, NOT_FOUND_MESSAGE)
    return composition


def _lock_composition(session: Session, comp_id: uuid.UUID) -> CompensationComposition:
    """Lock the identity row so version and revision numbers serialise."""
    composition = session.exec(
        select(CompensationComposition)
        .where(CompensationComposition.id == comp_id)
        .with_for_update()
    ).first()
    if composition is None:
        raise DomainError(PayrollErrorCode.NOT_FOUND, NOT_FOUND_MESSAGE)
    return composition


def _version_state(session: Session, comp_id: uuid.UUID) -> tuple[int, int]:
    """Return the current version number and the total number of versions."""
    version_no, version_count = session.exec(
        select(
            func.max(CompensationCompositionVersion.version_no),
            func.count(),
        )
        .select_from(CompensationCompositionVersion)
        .where(CompensationCompositionVersion.comp_id == comp_id)
    ).one()
    if version_no is None:
        raise DomainError(PayrollErrorCode.INVALID_REFERENCE, MISSING_VERSION_MESSAGE)
    return version_no, version_count


def _identity_snapshot(
    composition: CompensationComposition,
    *,
    current_version_no: int,
    version_count: int,
) -> dict[str, Any]:
    return {
        "company_id": str(composition.company_id),
        "comp_code": composition.comp_code,
        "comp_name": composition.comp_name,
        "note": composition.note,
        "is_active": composition.is_active,
        "current_version_no": current_version_no,
        "version_count": version_count,
    }


def _current_versions(
    session: Session, comp_ids: list[uuid.UUID]
) -> dict[uuid.UUID, tuple[CompensationCompositionVersion, int]]:
    """Return each composition's highest version and its total version count."""
    if not comp_ids:
        return {}
    stats = (
        select(
            col(CompensationCompositionVersion.comp_id).label("comp_id"),
            func.max(col(CompensationCompositionVersion.version_no)).label(
                "max_version_no"
            ),
            func.count().label("version_count"),
        )
        .where(col(CompensationCompositionVersion.comp_id).in_(comp_ids))
        .group_by(col(CompensationCompositionVersion.comp_id))
        .subquery()
    )
    rows = session.exec(
        select(CompensationCompositionVersion, stats.c.version_count).join(
            stats,
            and_(
                col(CompensationCompositionVersion.comp_id) == stats.c.comp_id,
                col(CompensationCompositionVersion.version_no)
                == stats.c.max_version_no,
            ),
        )
    ).all()
    return {version.comp_id: (version, count) for version, count in rows}


def _revision_numbers(
    session: Session, comp_ids: list[uuid.UUID]
) -> dict[uuid.UUID, int]:
    if not comp_ids:
        return {}
    rows = session.exec(
        select(
            col(PayrollConfigRevision.entity_id),
            func.max(col(PayrollConfigRevision.version_no)),
        )
        .where(
            PayrollConfigRevision.entity_type == ENTITY_TYPE,
            col(PayrollConfigRevision.entity_id).in_(comp_ids),
        )
        .group_by(col(PayrollConfigRevision.entity_id))
    ).all()
    return dict(rows)


def _usage_positions(
    session: Session, comp_ids: list[uuid.UUID]
) -> dict[uuid.UUID, list[Position]]:
    if not comp_ids:
        return {}
    rows = session.exec(
        select(PositionPayrollConfig.comp_id, Position)
        .select_from(PositionPayrollConfig)
        .join(Position, col(PositionPayrollConfig.position_id) == col(Position.id))
        .where(col(PositionPayrollConfig.comp_id).in_(comp_ids))
        .order_by(col(Position.position_code).asc())
    ).all()
    positions: dict[uuid.UUID, list[Position]] = {}
    for comp_id, position in rows:
        positions.setdefault(comp_id, []).append(position)
    return positions


def _public_many(
    session: Session, compositions: list[CompensationComposition]
) -> list[CompositionPublic]:
    if not compositions:
        return []
    comp_ids = [composition.id for composition in compositions]
    versions = _current_versions(session, comp_ids)
    revision_numbers = _revision_numbers(session, comp_ids)
    positions = _usage_positions(session, comp_ids)

    result: list[CompositionPublic] = []
    for composition in compositions:
        version, version_count = versions[composition.id]
        usage = positions.get(composition.id, [])
        result.append(
            CompositionPublic(
                id=composition.id,
                company_id=composition.company_id,
                comp_code=composition.comp_code,
                comp_name=composition.comp_name,
                is_active=composition.is_active,
                note=composition.note,
                created_at=composition.created_at,
                updated_at=composition.updated_at,
                revision_no=revision_numbers.get(composition.id, 0),
                version_count=version_count,
                position_count=len(usage),
                positions=[
                    CompositionPositionPublic(
                        id=position.id,
                        position_code=position.position_code,
                        position_name=position.position_name,
                        is_active=position.is_active,
                    )
                    for position in usage
                ],
                current_version=CompositionVersionPublic.model_validate(version),
            )
        )
    return result


def _public_one(
    session: Session, composition: CompensationComposition
) -> CompositionPublic:
    return _public_many(session, [composition])[0]


def _position_blockers(
    session: Session, comp_id: uuid.UUID
) -> tuple[int, list[Blocker]]:
    references = PositionPayrollConfig.comp_id == comp_id
    query = BlockerQuery(
        type="position",
        count_statement=select(func.count())
        .select_from(PositionPayrollConfig)
        .where(references),
        rows_statement=select(
            Position.id, Position.position_code, Position.position_name
        )
        .select_from(PositionPayrollConfig)
        .join(Position, col(PositionPayrollConfig.position_id) == col(Position.id))
        .where(references)
        .order_by(col(Position.position_code).asc()),
    )
    return collect_blockers(session, [query], max_entries=PAYROLL_MAX_BLOCKERS)


def list_compositions(
    session: Session,
    *,
    company_id: uuid.UUID,
    keyword: str | None,
    is_active: bool | None,
    skip: int,
    limit: int,
) -> CompositionsPublic:
    """List one company's compositions ordered by business code."""
    get_company_or_404(session, company_id)
    statement = select(CompensationComposition)
    count_statement = select(func.count()).select_from(CompensationComposition)

    filters: list[ColumnElement[bool]] = [
        col(CompensationComposition.company_id) == company_id
    ]
    normalized_keyword = keyword.strip() if keyword else ""
    if normalized_keyword:
        pattern = f"%{normalized_keyword}%"
        filters.append(
            or_(
                col(CompensationComposition.comp_code).ilike(pattern),
                col(CompensationComposition.comp_name).ilike(pattern),
            )
        )
    if is_active is not None:
        filters.append(col(CompensationComposition.is_active) == is_active)
    statement = statement.where(*filters)
    count_statement = count_statement.where(*filters)

    statement = statement.order_by(col(CompensationComposition.comp_code).asc())
    items, count = paginate(session, statement, count_statement, skip=skip, limit=limit)
    return CompositionsPublic(
        data=_public_many(session, items),
        count=count,
    )


def get_composition(session: Session, comp_id: uuid.UUID) -> CompositionPublic:
    """Return one composition with the current version and usage positions."""
    return _public_one(session, _get_composition_or_404(session, comp_id))


def create_composition(
    session: Session,
    payload: CompositionCreate,
    *,
    actor: User,
) -> CompositionPublic:
    """Create the identity, version 1, and revision 1 in one transaction."""
    get_company_or_404(session, payload.company_id)
    existing = session.exec(
        select(CompensationComposition.id).where(
            CompensationComposition.company_id == payload.company_id,
            CompensationComposition.comp_code == payload.comp_code,
        )
    ).first()
    if existing is not None:
        raise _duplicate_code_error()

    composition = CompensationComposition(
        company_id=payload.company_id,
        comp_code=payload.comp_code,
        comp_name=payload.comp_name,
        is_active=payload.is_active,
        note=payload.note,
    )
    session.add(composition)
    version = CompensationCompositionVersion(
        comp_id=composition.id,
        version_no=1,
        base_salary=payload.base_salary,
        hightemp_subsidy=payload.hightemp_subsidy,
        performance_salary=payload.performance_salary,
        overtime_pay=payload.overtime_pay,
        confidentiality_allowance=payload.confidentiality_allowance,
        social_subsidy=payload.social_subsidy,
        noncompete_subsidy=payload.noncompete_subsidy,
        total_package=payload.computed_total(),
        created_by=actor.id,
        created_by_name=user_display_name(actor),
    )
    session.add(version)
    try:
        revisions.append_revision(
            session,
            entity_type=ENTITY_TYPE,
            entity_id=composition.id,
            snapshot=_identity_snapshot(
                composition, current_version_no=1, version_count=1
            ),
            change_note=None,
            actor=actor,
        )
        session.commit()
    except IntegrityError:
        session.rollback()
        raise _duplicate_code_error()
    session.refresh(composition)
    return _public_one(session, composition)


def update_composition(
    session: Session,
    comp_id: uuid.UUID,
    payload: CompositionUpdate,
    *,
    actor: User,
) -> CompositionPublic:
    """Apply metadata changes and append a revision; amounts are immutable here."""
    composition = _lock_composition(session, comp_id)
    revision_no = revisions.current_revision_no(
        session, entity_type=ENTITY_TYPE, entity_id=composition.id
    )
    if payload.base_revision_no != revision_no:
        raise _revision_conflict()

    changes = payload.change_fields()
    if not changes:
        session.commit()
        return _public_one(session, composition)

    if changes.get("is_active") is False and composition.is_active:
        count, blockers = _position_blockers(session, composition.id)
        if count:
            raise DomainError(
                PayrollErrorCode.DEACTIVATE_BLOCKED,
                f"无法停用：仍有 {count} 个岗位引用该薪资构成",
                field_errors={"is_active": DEACTIVATE_FIELD_MESSAGE},
                blockers=blockers,
                blocker_count=count,
            )

    active_changed = (
        "is_active" in changes and changes["is_active"] != composition.is_active
    )
    for field, value in changes.items():
        setattr(composition, field, value)
    composition.updated_at = get_datetime_utc()
    session.add(composition)

    current_version_no, version_count = _version_state(session, composition.id)
    revisions.append_revision(
        session,
        entity_type=ENTITY_TYPE,
        entity_id=composition.id,
        snapshot=_identity_snapshot(
            composition,
            current_version_no=current_version_no,
            version_count=version_count,
        ),
        change_note=payload.change_note,
        actor=actor,
    )
    if active_changed:
        config_staleness.mark_composition_months_stale(
            session,
            company_id=composition.company_id,
            comp_id=composition.id,
        )
    session.commit()
    session.refresh(composition)
    return _public_one(session, composition)


def list_versions(
    session: Session, comp_id: uuid.UUID, *, skip: int, limit: int
) -> CompositionVersionsPublic:
    """List immutable amount versions newest first."""
    _get_composition_or_404(session, comp_id)
    filters = (CompensationCompositionVersion.comp_id == comp_id,)
    versions, count = paginate(
        session,
        select(CompensationCompositionVersion)
        .where(*filters)
        .order_by(col(CompensationCompositionVersion.version_no).desc()),
        select(func.count())
        .select_from(CompensationCompositionVersion)
        .where(*filters),
        skip=skip,
        limit=limit,
    )
    return CompositionVersionsPublic(
        data=[CompositionVersionPublic.model_validate(version) for version in versions],
        count=count,
    )


def get_version(
    session: Session, comp_id: uuid.UUID, version_id: uuid.UUID
) -> CompositionVersionPublic:
    """Return one version, scoped to its composition."""
    _get_composition_or_404(session, comp_id)
    version = session.get(CompensationCompositionVersion, version_id)
    if version is None or version.comp_id != comp_id:
        raise DomainError(PayrollErrorCode.NOT_FOUND, MISSING_VERSION_MESSAGE)
    return CompositionVersionPublic.model_validate(version)


def create_version(
    session: Session,
    comp_id: uuid.UUID,
    payload: CompositionVersionCreate,
    *,
    actor: User,
) -> CompositionVersionPublic:
    """Append version ``MAX(version_no) + 1`` guarded by ``base_version_no``."""
    composition = _lock_composition(session, comp_id)
    current_version_no, _ = _version_state(session, composition.id)
    if payload.base_version_no != current_version_no:
        raise _version_conflict()

    current_version = session.exec(
        select(CompensationCompositionVersion).where(
            CompensationCompositionVersion.comp_id == composition.id,
            CompensationCompositionVersion.version_no == current_version_no,
        )
    ).one()
    value_changed = any(
        getattr(payload, key) != getattr(current_version, key)
        for key in COMPOSITION_AMOUNT_KEYS
    )

    version = CompensationCompositionVersion(
        comp_id=composition.id,
        version_no=current_version_no + 1,
        base_salary=payload.base_salary,
        hightemp_subsidy=payload.hightemp_subsidy,
        performance_salary=payload.performance_salary,
        overtime_pay=payload.overtime_pay,
        confidentiality_allowance=payload.confidentiality_allowance,
        social_subsidy=payload.social_subsidy,
        noncompete_subsidy=payload.noncompete_subsidy,
        total_package=payload.computed_total(),
        change_note=payload.change_note,
        created_by=actor.id,
        created_by_name=user_display_name(actor),
    )
    session.add(version)
    if value_changed:
        config_staleness.mark_composition_months_stale(
            session,
            company_id=composition.company_id,
            comp_id=composition.id,
        )
    try:
        session.commit()
    except IntegrityError:
        session.rollback()
        raise _version_conflict()
    session.refresh(version)
    return CompositionVersionPublic.model_validate(version)


def list_composition_revisions(
    session: Session, comp_id: uuid.UUID, *, skip: int, limit: int
) -> ConfigRevisionsPublic:
    """List identity revisions for one composition newest first."""
    _get_composition_or_404(session, comp_id)
    return revisions.list_revisions(
        session,
        entity_type=ENTITY_TYPE,
        entity_id=comp_id,
        skip=skip,
        limit=limit,
    )


def get_composition_revision(
    session: Session, comp_id: uuid.UUID, revision_id: uuid.UUID
) -> ConfigRevisionPublic:
    """Return one identity revision, scoped to its composition."""
    _get_composition_or_404(session, comp_id)
    return revisions.get_revision_or_404(
        session,
        entity_type=ENTITY_TYPE,
        entity_id=comp_id,
        revision_id=revision_id,
    )
