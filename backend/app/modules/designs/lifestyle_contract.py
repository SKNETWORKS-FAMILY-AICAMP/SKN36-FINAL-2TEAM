
from typing import Annotated, Literal, get_args

from pydantic import (
    Field,
    StrictBool,
    StringConstraints,
    model_validator,
)

from .schemas import DesignInput


LifestyleType = Literal[
    "growth",
    "health",
    "convenience",
    "leisure",
    "food",
    "pet",
    "vehicle",
    "balanced",
    "home",
    "rest",
]

FacilityCategory = Literal[
    "education",
    "health",
    "convenience",
    "leisure",
    "food",
    "pet",
    "vehicle",
]

LifestylePriority = Literal[
    "housing",
    "commute",
    "life",
    "balanced",
]

LifestyleCode = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        min_length=1,
        max_length=100,
    ),
]

Rationale = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        min_length=1,
        max_length=1000,
    ),
]

Weight = Annotated[
    float,
    Field(
        strict=True,
        ge=0,
        le=1,
        allow_inf_nan=False,
    ),
]

ALLOWED_LIFESTYLE_TYPES = get_args(LifestyleType)


class LifestyleMessage(DesignInput):
    """생활 유형 분석에 사용할 사용자 발화."""

    id: LifestyleCode
    role: Literal["user"]

    text: Annotated[
        str,
        StringConstraints(
            strip_whitespace=True,
            min_length=1,
            max_length=1200,
        ),
    ]


class LifestyleClassificationInput(DesignInput):
    """R2-T01 생활 유형 분류 입력."""

    messages: Annotated[
        list[LifestyleMessage],
        Field(min_length=1, max_length=5),
    ]

    explicit_priority: LifestylePriority | None

    allowed_types: Annotated[
        list[LifestyleType],
        Field(min_length=1, max_length=10),
    ]

    @model_validator(mode="after")
    def validate_unique_values(self):
        message_ids = [
            message.id for message in self.messages
        ]

        if len(message_ids) != len(set(message_ids)):
            raise ValueError("Duplicate message IDs")

        if len(self.allowed_types) != len(
            set(self.allowed_types)
        ):
            raise ValueError("Duplicate lifestyle types")

        return self


class LifestyleCandidate(DesignInput):
    """실제 사용자 발화를 근거로 제안한 생활 유형."""

    type: LifestyleType

    evidence_message_ids: Annotated[
        list[LifestyleCode],
        Field(min_length=1, max_length=5),
    ]

    rationale: Rationale

    @model_validator(mode="after")
    def validate_evidence_ids(self):
        if len(self.evidence_message_ids) != len(
            set(self.evidence_message_ids)
        ):
            raise ValueError("Duplicate evidence IDs")

        return self


class LifestyleClassificationResult(DesignInput):
    """R2-T01 생활 유형 분류 결과."""

    candidates: Annotated[
        list[LifestyleCandidate],
        Field(max_length=3),
    ]

    missing_categories: Annotated[
        list[FacilityCategory],
        Field(max_length=7),
    ]

    followup_question: Rationale | None

    @model_validator(mode="after")
    def validate_unique_candidates(self):
        types = [
            candidate.type
            for candidate in self.candidates
        ]

        if len(types) != len(set(types)):
            raise ValueError(
                "Duplicate lifestyle candidates"
            )

        if len(self.missing_categories) != len(
            set(self.missing_categories)
        ):
            raise ValueError(
                "Duplicate missing categories"
            )

        return self


class UpperWeights(DesignInput):
    """주거비, 통근, 생활시설 상위 가중치."""

    housing_cost: Weight
    commute: Weight
    facility: Weight

    @model_validator(mode="after")
    def validate_weight_sum(self):
        total = (
            self.housing_cost
            + self.commute
            + self.facility
        )

        if abs(total - 1.0) > 1e-6:
            raise ValueError(
                "Upper weights must sum to 1"
            )

        return self


class LifestyleWeightInput(DesignInput):
    """R2-T02 대화 기반 가중치 제안 입력."""

    messages: Annotated[
        list[LifestyleMessage],
        Field(min_length=1, max_length=5),
    ]

    lifestyle_type: LifestyleType | None

    priority: LifestylePriority

    facility_catalog_version: LifestyleCode

    active_facility_codes: Annotated[
        list[LifestyleCode],
        Field(min_length=1, max_length=100),
    ]

    @model_validator(mode="after")
    def validate_unique_values(self):
        message_ids = [
            message.id for message in self.messages
        ]

        if len(message_ids) != len(set(message_ids)):
            raise ValueError("Duplicate message IDs")

        if len(self.active_facility_codes) != len(
            set(self.active_facility_codes)
        ):
            raise ValueError("Duplicate facility codes")

        return self


class LifestyleWeightResult(DesignInput):
    """AI가 사용자 대화를 분석하여 제안한 가중치."""

    upper: UpperWeights

    facility_weights: Annotated[
        dict[LifestyleCode, Weight],
        Field(max_length=100),
    ] | None

    rationale: Rationale

    requires_confirmation: StrictBool

    weight_rule_version: LifestyleCode

    @model_validator(mode="after")
    def validate_suggestion(self):

        # AI 제안은 사용자 확정값으로 사용할 수 없다.
        if not self.requires_confirmation:
            raise ValueError(
                "User confirmation is required"
            )

        # 생활시설 비중이 비활성화된 경우
        if self.upper.facility == 0:
            if self.facility_weights is not None:
                raise ValueError(
                    "Inactive facility weights must be null"
                )

            return self

        # 생활시설 비중이 활성화된 경우
        if not self.facility_weights:
            raise ValueError(
                "Facility weights are required"
            )

        total = sum(
            self.facility_weights.values()
        )

        if abs(total - 1.0) > 1e-6:
            raise ValueError(
                "Facility weights must sum to 1"
            )

        return self
