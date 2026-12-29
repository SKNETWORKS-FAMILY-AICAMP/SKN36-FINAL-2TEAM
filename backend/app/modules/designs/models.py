from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import (
    BigInteger, CheckConstraint, DateTime, ForeignKey, ForeignKeyConstraint, Index, JSON, String, UniqueConstraint,
    Uuid, false, func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from ...db.base import Base


class Design(Base):
    __tablename__ = "designs"
    __table_args__ = (
        CheckConstraint("assets >= 0", name="ck_designs_assets"),
        CheckConstraint("monthly_income >= 0", name="ck_designs_monthly_income"),
        CheckConstraint("emergency_reserve_won >= 0", name="ck_designs_emergency_reserve"),
        CheckConstraint("savings_goal_won >= 0", name="ck_designs_savings_goal"),
        CheckConstraint("income_type IN ('ACTUAL', 'EXPECTED')", name="ck_designs_income_type"),
        CheckConstraint("status IN ('DRAFT', 'CONFIRMED')", name="ck_designs_status"),
        CheckConstraint("version >= 1", name="ck_designs_version"),
        ForeignKeyConstraint(
            ["design_id", "active_revision_id"], ["design.design_revisions.design_id", "design.design_revisions.revision_id"],
            name="fk_designs_active_revision", use_alter=True,
        ),
        Index("ix_designs_owner_updated", "user_id", "updated_at", "design_id"),
        {"schema": "design"},
    )

    design_id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("account.users.user_id", ondelete="CASCADE"))
    title: Mapped[str] = mapped_column(String(200))
    assets: Mapped[int | None] = mapped_column(BigInteger)
    monthly_income: Mapped[int | None] = mapped_column(BigInteger)
    income_type: Mapped[str | None] = mapped_column(String(8))
    profile: Mapped[dict | None] = mapped_column(JSON(none_as_null=True).with_variant(JSONB(none_as_null=True), "postgresql"))
    emergency_reserve_won: Mapped[int | None] = mapped_column(BigInteger)
    savings_goal_won: Mapped[int | None] = mapped_column(BigInteger)
    active_revision_id: Mapped[UUID | None] = mapped_column(Uuid)
    expenses: Mapped[list[dict]] = mapped_column(JSON().with_variant(JSONB(), "postgresql"), server_default="[]")
    location: Mapped[dict | None] = mapped_column(JSON(none_as_null=True).with_variant(JSONB(none_as_null=True), "postgresql"))
    housing: Mapped[dict | None] = mapped_column(JSON(none_as_null=True).with_variant(JSONB(none_as_null=True), "postgresql"))
    version: Mapped[int] = mapped_column(server_default="1")
    status: Mapped[str] = mapped_column(String(9), server_default="DRAFT")
    calculation_stale: Mapped[bool] = mapped_column(server_default=false())
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class DesignRevision(Base):
    __tablename__ = "design_revisions"
    __table_args__ = (
        UniqueConstraint("design_id", "revision_no", name="uq_design_revisions_number"),
        UniqueConstraint("design_id", "revision_id", name="uq_design_revisions_owner_id"),
        UniqueConstraint("calculation_id", name="uq_design_revisions_calculation"),
        CheckConstraint("revision_no >= 1", name="ck_design_revisions_number"),
        CheckConstraint(
            "(calculation_id IS NULL AND draft_version IS NULL) OR "
            "(calculation_id IS NOT NULL AND draft_version IS NOT NULL AND draft_version >= 1)",
            name="ck_design_revisions_calculation_ref",
        ),
        {"schema": "design"},
    )

    revision_id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    design_id: Mapped[UUID] = mapped_column(ForeignKey("design.designs.design_id", ondelete="CASCADE"))
    revision_no: Mapped[int]
    # The source calculation row can be replaced by a recalculation of the same draft.
    calculation_id: Mapped[UUID | None] = mapped_column(Uuid)
    draft_version: Mapped[int | None]
    input: Mapped[dict] = mapped_column(JSON().with_variant(JSONB(), "postgresql"))
    calculation: Mapped[dict] = mapped_column(JSON().with_variant(JSONB(), "postgresql"))
    data_version: Mapped[str] = mapped_column(String(100))
    formula_version: Mapped[str] = mapped_column(String(100))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class DesignCalculation(Base):
    __tablename__ = "design_calculations"
    __table_args__ = (
        CheckConstraint("draft_version >= 1", name="ck_design_calculations_version"),
        UniqueConstraint("calculation_id", name="uq_design_calculations_calculation"),
        {"schema": "design"},
    )

    design_id: Mapped[UUID] = mapped_column(ForeignKey("design.designs.design_id", ondelete="CASCADE"), primary_key=True)
    draft_version: Mapped[int] = mapped_column(primary_key=True)
    calculation_id: Mapped[UUID | None] = mapped_column(Uuid)
    input: Mapped[dict] = mapped_column(JSON().with_variant(JSONB(), "postgresql"))
    calculation: Mapped[dict] = mapped_column(JSON().with_variant(JSONB(), "postgresql"))
    data_version: Mapped[str] = mapped_column(String(100))
    formula_version: Mapped[str] = mapped_column(String(100))
    calculated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class LifestyleQuestionSet(Base):
    __tablename__ = "lifestyle_question_sets"
    __table_args__ = (
        UniqueConstraint("revision_id", "question_version", "selection_key", name="uq_lifestyle_question_selection"),
        {"schema": "design"},
    )

    question_set_id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    revision_id: Mapped[UUID] = mapped_column(ForeignKey("design.design_revisions.revision_id", ondelete="CASCADE"))
    question_version: Mapped[str] = mapped_column(String(32))
    selection_key: Mapped[str] = mapped_column(String(150))


class LifestyleProfile(Base):
    __tablename__ = "lifestyle_profiles"
    __table_args__ = {"schema": "design"}

    profile_id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    question_set_id: Mapped[UUID] = mapped_column(
        ForeignKey("design.lifestyle_question_sets.question_set_id", ondelete="CASCADE"),
    )
    suggestion: Mapped[dict] = mapped_column(JSON().with_variant(JSONB(), "postgresql"))
    model_version: Mapped[str] = mapped_column(String(100))


class RecommendationWeights(Base):
    __tablename__ = "preference_weights"

    __table_args__ = (
        UniqueConstraint(
            "revision_id",
            "version",
            name="uq_preference_weights_version",
        ),
        CheckConstraint(
            "version >= 1",
            name="ck_preference_weights_version",
        ),
        {"schema": "design"},
    )

    weight_id: Mapped[UUID] = mapped_column(
        Uuid,
        primary_key=True,
        default=uuid4,
    )

    revision_id: Mapped[UUID] = mapped_column(
        ForeignKey(
            "design.design_revisions.revision_id",
            ondelete="CASCADE",
        ),
    )

    version: Mapped[int]

    weights: Mapped[dict] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"),
    )

    lifestyle_profile_id: Mapped[UUID | None] = mapped_column(
        ForeignKey(
            "design.lifestyle_profiles.profile_id",
            ondelete="SET NULL",
        ),
    )

    created_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True),
        server_default=func.now(),
        nullable=True,
    )
