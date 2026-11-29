"""Append-only configuration revisions shared by every payroll config slice.

A revision is the complete aggregate snapshot of one configuration entity at a
save. Composition amount changes are version rows instead; composition
identity metadata uses this table. Revision numbers are monotonically
increasing per entity and guarded by the caller's entity row lock.
"""

import uuid
from typing import Any

from sqlalchemy import func
from sqlmodel import Session, col, select

from app.core.errors import DomainError
from app.enums import PayrollConfigEntityType
from app.models import PayrollConfigRevision, User, get_datetime_utc
from app.schemas_payroll.config import ConfigRevisionPublic, ConfigRevisionsPublic
from app.services.common import paginate
from app.services.payroll.common import user_display_name
from app.services.payroll.errors import PayrollErrorCode

REVISION_NOT_FOUND_MESSAGE = "配置修订不存在"
REVISION_CONFLICT_MESSAGE = "配置已被他人修改，请刷新后重试"


def revision_conflict_error() -> DomainError:
    """The 409 returned when ``base_revision_no`` is stale."""
    return DomainError(
        PayrollErrorCode.CONFIG_REVISION_CONFLICT,
        REVISION_CONFLICT_MESSAGE,
        field_errors={"base_revision_no": REVISION_CONFLICT_MESSAGE},
    )


def current_revision_no(
    session: Session,
    *,
    entity_type: PayrollConfigEntityType,
    entity_id: uuid.UUID,
) -> int:
    """Return the highest revision number, or 0 before the first revision."""
    revision_no = session.exec(
        select(func.max(PayrollConfigRevision.version_no)).where(
            PayrollConfigRevision.entity_type == entity_type,
            PayrollConfigRevision.entity_id == entity_id,
        )
    ).one()
    return revision_no or 0


def latest_revision_numbers(
    session: Session,
    *,
    entity_type: PayrollConfigEntityType,
    entity_ids: list[uuid.UUID],
) -> dict[uuid.UUID, int]:
    """Return each entity's highest revision number in one query."""
    if not entity_ids:
        return {}
    rows = session.exec(
        select(
            col(PayrollConfigRevision.entity_id),
            func.max(col(PayrollConfigRevision.version_no)),
        )
        .where(
            PayrollConfigRevision.entity_type == entity_type,
            col(PayrollConfigRevision.entity_id).in_(entity_ids),
        )
        .group_by(col(PayrollConfigRevision.entity_id))
    ).all()
    return dict(rows)


def append_revision(
    session: Session,
    *,
    entity_type: PayrollConfigEntityType,
    entity_id: uuid.UUID,
    snapshot: dict[str, Any],
    change_note: str | None,
    actor: User,
) -> PayrollConfigRevision:
    """Stage one revision; the caller commits inside its entity transaction."""
    revision = PayrollConfigRevision(
        entity_type=entity_type,
        entity_id=entity_id,
        version_no=current_revision_no(
            session, entity_type=entity_type, entity_id=entity_id
        )
        + 1,
        snapshot=snapshot,
        change_note=change_note,
        changed_by=actor.id,
        changed_by_name=user_display_name(actor),
        changed_at=get_datetime_utc(),
    )
    session.add(revision)
    return revision


def list_revisions(
    session: Session,
    *,
    entity_type: PayrollConfigEntityType,
    entity_id: uuid.UUID,
    skip: int,
    limit: int,
) -> ConfigRevisionsPublic:
    """Return newest-first revisions for one configuration entity."""
    filters = (
        PayrollConfigRevision.entity_type == entity_type,
        PayrollConfigRevision.entity_id == entity_id,
    )
    rows, count = paginate(
        session,
        select(PayrollConfigRevision)
        .where(*filters)
        .order_by(col(PayrollConfigRevision.version_no).desc()),
        select(func.count()).select_from(PayrollConfigRevision).where(*filters),
        skip=skip,
        limit=limit,
    )
    return ConfigRevisionsPublic(
        data=[ConfigRevisionPublic.model_validate(row) for row in rows],
        count=count,
    )


def get_revision_or_404(
    session: Session,
    *,
    entity_type: PayrollConfigEntityType,
    entity_id: uuid.UUID,
    revision_id: uuid.UUID,
) -> ConfigRevisionPublic:
    """Return one revision, scoped to its entity type and id."""
    revision = session.get(PayrollConfigRevision, revision_id)
    if (
        revision is None
        or revision.entity_type != entity_type
        or revision.entity_id != entity_id
    ):
        raise DomainError("not_found", REVISION_NOT_FOUND_MESSAGE)
    return ConfigRevisionPublic.model_validate(revision)
