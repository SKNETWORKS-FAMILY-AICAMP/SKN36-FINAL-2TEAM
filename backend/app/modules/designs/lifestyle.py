from dataclasses import dataclass
from uuid import UUID, uuid5

from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from ...api.errors import ApiError
from ...integrations.lifestyle_ai import LifestyleAIClient, LifestyleAIUnavailable
from .condition_extraction import extract_conditions
from .lifestyle_schemas import (
    AnalyzeConditions, AnalyzeRequest, AnalyzeResponse, Answer, ConditionsResponse, LifestyleSuggestion, Question,
    QuestionsRequest, QuestionsResponse,
    UpdateWeights, WeightsResponse,
)
from .models import Design, DesignRevision, LifestyleProfile, LifestyleQuestionSet, RecommendationWeights
from .service import _check_draft_version, _lock_active_owner, _owned_design
from .weights import FACILITY_CODES, normalize_weights


QUESTION_VERSION = "lifestyle-v1"


@dataclass(frozen=True)
class Template:
    category: str
    prompt: str
    options: tuple[str, ...]


TEMPLATES = {
    "budget": Template("HOUSING_COST", "주거비를 낮추는 것이 얼마나 중요한가요?", ("매우 중요", "어느 정도 중요", "덜 중요")),
    "commute": Template("COMMUTE", "통근시간을 줄이는 것이 얼마나 중요한가요?", ("매우 중요", "어느 정도 중요", "덜 중요")),
    "facility": Template("FACILITY", "걸어서 생활시설을 이용하는 것이 얼마나 중요한가요?", ("매우 중요", "어느 정도 중요", "덜 중요")),
    "food": Template("FOOD", "집 근처 음식점이나 카페를 얼마나 자주 이용하나요?", ("자주 이용", "가끔 이용", "거의 이용 안 함")),
    "health": Template("HEALTH", "집 근처에 있으면 가장 좋은 건강 관련 시설은 무엇인가요?", ("병원", "약국", "운동시설", "특별히 없음")),
}


def get_questions(db: Session, owner_id: UUID, design_id: UUID, body: QuestionsRequest) -> QuestionsResponse:
    if body.mode == "conditions":
        return _get_condition_question(db, owner_id, design_id, body)
    return _issue_lifestyle_questions(db, owner_id, design_id, body)


def _get_condition_question(db: Session, owner_id: UUID, design_id: UUID, body: QuestionsRequest) -> QuestionsResponse:
    design = _owned_design(db, owner_id, design_id)
    if body.revision_id is not None or body.answers:
        raise ApiError(422, "INVALID_ANSWERS", "조건 질문은 현재 초안에서 시작해 주세요.")
    question_set_id = _conditions_question_set(design)
    return QuestionsResponse(question_set_id=question_set_id, questions=[Question(
        question_id=uuid5(question_set_id, "conditions"), category="CONDITIONS", options=[],
        prompt="희망 지역, 보증금, 월세, 통근시간 상한, 원하는 주택 유형을 아는 만큼 알려주세요.",
    )])


def _issue_lifestyle_questions(db: Session, owner_id: UUID, design_id: UUID, body: QuestionsRequest) -> QuestionsResponse:
    _lock_active_owner(db, owner_id)
    design = _owned_design(db, owner_id, design_id, for_update=True)
    revision_id = body.revision_id or design.active_revision_id
    if revision_id is None:
        raise ApiError(422, "INVALID_ANSWERS", "질문을 시작하기 전에 설계를 확정해 주세요.")
    _owned_revision(db, design, revision_id)

    existing = list(db.scalars(select(LifestyleQuestionSet).where(
        LifestyleQuestionSet.revision_id == revision_id, LifestyleQuestionSet.question_version == QUESTION_VERSION,
    )))
    issued_keys = {key for question_set in existing for key in question_set.selection_key.split(",")}
    prior = _validate_answers(revision_id, issued_keys, body.answers)
    pending = [key for key in TEMPLATES if key not in prior][:body.max_questions]
    selection_key = ",".join(key for key in TEMPLATES if key in prior or key in pending)
    question_set = next((item for item in existing if item.selection_key == selection_key), None)
    if question_set is None:
        question_set = LifestyleQuestionSet(revision_id=revision_id, question_version=QUESTION_VERSION,
                                            selection_key=selection_key)
        db.add(question_set)
        db.flush()
    result = QuestionsResponse(
        question_set_id=question_set.question_set_id, questions=[_question(revision_id, key) for key in pending],
    )
    db.commit()
    return result


def analyze_conditions(db: Session, owner_id: UUID, design_id: UUID, body: AnalyzeConditions) -> ConditionsResponse:
    design = _owned_design(db, owner_id, design_id)
    _check_draft_version(design, body.version)
    if body.question_set_id != _conditions_question_set(design) or not body.message.strip():
        raise ApiError(422, "INVALID_ANSWERS", "현재 설계 버전에서 조건 질문을 다시 받아 주세요.")
    return ConditionsResponse(version=design.version, extracted_conditions=extract_conditions(body.message))


def _conditions_question_set(design: Design) -> UUID:
    return uuid5(design.design_id, f"conditions-v1:{design.version}")


def analyze_lifestyle(
    db: Session, owner_id: UUID, design_id: UUID, body: AnalyzeRequest, ai: LifestyleAIClient,
) -> AnalyzeResponse:
    design = _owned_design(db, owner_id, design_id)
    question_set = _question_set_for_design(db, design, body.question_set_id)
    if question_set.question_version != QUESTION_VERSION:
        raise ApiError(422, "INVALID_ANSWERS", "질문을 다시 불러와 주세요.")
    question_keys = question_set.selection_key.split(",")
    answers = _validate_answers(question_set.revision_id, question_keys, body.answers)
    ai_answers = [{"category": TEMPLATES[key].category, "answer": answer} for key, answer in answers.items()]
    db.commit()  # Release the read transaction before calling the provider.
    suggestion = _request_suggestion(ai, ai_answers)

    _lock_active_owner(db, owner_id)
    design = _owned_design(db, owner_id, design_id)
    _question_set_for_design(db, design, body.question_set_id)
    missing = list(dict.fromkeys(TEMPLATES[key].category for key in question_keys if key not in answers))
    profile = LifestyleProfile(question_set_id=body.question_set_id,
                               suggestion={**suggestion.model_dump(mode="json"), "missing_categories": missing},
                               model_version=ai.model)
    db.add(profile)
    db.flush()
    result = AnalyzeResponse(profile_id=profile.profile_id, missing_categories=missing, **suggestion.model_dump())
    db.commit()
    return result


def update_weights(db: Session, owner_id: UUID, design_id: UUID, body: UpdateWeights) -> WeightsResponse:
    _lock_active_owner(db, owner_id)
    design = _owned_design(db, owner_id, design_id, for_update=True)
    _check_draft_version(design, body.version)
    _owned_revision(db, design, body.revision_id)
    if body.lifestyle_profile_id is not None:
        profile = db.get(LifestyleProfile, body.lifestyle_profile_id)
        question_set = db.get(LifestyleQuestionSet, profile.question_set_id) if profile is not None else None
        if question_set is None or question_set.revision_id != body.revision_id:
            raise ApiError(404, "DESIGN_NOT_FOUND", "이 설계의 생활 유형 제안을 찾을 수 없습니다.")

    weights = normalize_weights(body.weights)
    saved_weights = weights.model_dump(mode="json")
    previous = db.scalar(select(RecommendationWeights).where(
        RecommendationWeights.revision_id == body.revision_id,
    ).order_by(RecommendationWeights.version.desc()).limit(1))
    if previous is not None and previous.weights == saved_weights and previous.lifestyle_profile_id == body.lifestyle_profile_id:
        return WeightsResponse(weights=weights, version=previous.version, weight_id=previous.weight_id)
    item = RecommendationWeights(
        revision_id=body.revision_id, version=previous.version + 1 if previous else 1,
        weights=saved_weights, lifestyle_profile_id=body.lifestyle_profile_id,
    )
    db.add(item)
    db.flush()
    result = WeightsResponse(weights=weights, version=item.version, weight_id=item.weight_id)
    db.commit()
    return result


def _owned_revision(db: Session, design: Design, revision_id: UUID) -> DesignRevision:
    revision = db.get(DesignRevision, revision_id)
    if revision is None or revision.design_id != design.design_id:
        raise ApiError(404, "DESIGN_NOT_FOUND", "이 설계의 확정본을 찾을 수 없습니다.")
    return revision


def _question_set_for_design(db: Session, design: Design, question_set_id: UUID) -> LifestyleQuestionSet:
    question_set = db.get(LifestyleQuestionSet, question_set_id)
    if question_set is None:
        raise ApiError(404, "DESIGN_NOT_FOUND", "이 설계의 질문 세트를 찾을 수 없습니다.")
    _owned_revision(db, design, question_set.revision_id)
    return question_set


def _question(revision_id: UUID, key: str) -> Question:
    template = TEMPLATES[key]
    return Question(question_id=uuid5(revision_id, f"{QUESTION_VERSION}:{key}"), category=template.category,
                    prompt=template.prompt, options=list(template.options))


def _validate_answers(revision_id: UUID, keys: set[str] | list[str], answers: list[Answer]) -> dict[str, str]:
    allowed = {_question(revision_id, key).question_id: key for key in keys}
    result = {}
    for answer in answers:
        key = allowed.get(answer.question_id)
        if key is None or key in result or answer.answer not in TEMPLATES[key].options:
            raise ApiError(422, "INVALID_ANSWERS", "같은 설계에서 받은 질문과 선택지를 확인해 주세요.")
        result[key] = answer.answer
    return result


def _request_suggestion(ai: LifestyleAIClient, answers: list[dict[str, str]]) -> LifestyleSuggestion:
    try:
        suggestion = LifestyleSuggestion.model_validate(ai.analyze(answers, FACILITY_CODES))
        suggestion.weights = normalize_weights(suggestion.weights)
        return suggestion
    except (LifestyleAIUnavailable, ValidationError, ApiError):
        raise ApiError(502, "AI_UPSTREAM_ERROR", "가중치 제안을 가져오지 못했습니다. 직접 설정해 주세요.") from None
