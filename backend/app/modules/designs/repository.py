from datetime import datetime
from uuid import UUID

from sqlalchemy import select, tuple_
from sqlalchemy.orm import Session

from .models import Design, DesignRevision


def find_owned_design(db: Session, owner_id: UUID, design_id: UUID, *, for_update: bool = False) -> Design | None:
    query = select(Design).where(Design.user_id == owner_id, Design.design_id == design_id)
    if for_update:
        query = query.with_for_update()
    return db.scalar(query)


def list_owned_designs(db: Session, owner_id: UUID, limit: int,
                       before: tuple[datetime, UUID] | None) -> list[Design]:
    query = select(Design).where(Design.user_id == owner_id)
    if before is not None:
        query = query.where(tuple_(Design.updated_at, Design.design_id) < tuple_(*before))
    return list(db.scalars(query.order_by(Design.updated_at.desc(), Design.design_id.desc()).limit(limit)))


def find_revision_for_calculation(db: Session, design_id: UUID, calculation_id: UUID) -> DesignRevision | None:
    return db.scalar(select(DesignRevision).where(
        DesignRevision.design_id == design_id, DesignRevision.calculation_id == calculation_id,
    ))


def list_design_revisions(db: Session, design_id: UUID, limit: int, *, before: int | None = None) -> list[DesignRevision]:
    query = select(DesignRevision).where(DesignRevision.design_id == design_id)
    if before is not None:
        query = query.where(DesignRevision.revision_no < before)
    return list(db.scalars(query.order_by(DesignRevision.revision_no.desc()).limit(limit)))
