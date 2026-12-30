"""공개 가능한 도우미 답변 정보."""

from typing import Annotated, Literal

from pydantic import Field, StringConstraints

from ..designs.schemas import DesignInput
from ..legal.guest import LegalCitation


AnswerStatus = Literal[
    "ANSWERED",
    "CLARIFICATION_REQUIRED",
    "NO_EVIDENCE",
]

PublicText = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        min_length=1,
        max_length=2000,
    ),
]


class AssistantPublicMetadata(DesignInput):
    """대화에 저장할 공개 응답 정보."""

    answer_status: AnswerStatus

    legal_answer_status: AnswerStatus | None = None

    followup_question: PublicText | None = None

    citations: Annotated[
        list[LegalCitation],
        Field(max_length=30),
    ] = Field(default_factory=list)

    warnings: Annotated[
        list[PublicText],
        Field(max_length=10),
    ] = Field(default_factory=list)
