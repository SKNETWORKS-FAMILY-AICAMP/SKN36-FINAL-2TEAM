from dataclasses import dataclass
from json import dumps
from uuid import UUID, uuid4, uuid5

from pydantic import ValidationError
from sqlalchemy import select, text
from sqlalchemy.orm import Session

from ...api.errors import ApiError
from ...db.v08 import bind_actor, uses_v08
from ...integrations.lifestyle_ai import LifestyleAIClient, LifestyleAIUnavailable
from . import v08, v08_revisions
from .condition_extraction import extract_conditions
from .lifestyle_schemas import (
    AnalyzeConditions, AnalyzeRequest, AnalyzeResponse, Answer, ConditionsResponse, LifestyleSuggestion, Question,
    QuestionsRequest, QuestionsResponse,
    UpdateWeights, WeightsResponse,
)
from .models import Design, DesignRevision, LifestyleProfile, LifestyleQuestionSet, RecommendationWeights
from .service import _check_draft_version, _lock_active_owner, _owned_design
from .weights import FACILITY_CODES, normalize_weights
from .lifestyle_schemas import (
    DraftQuestionsRequest,
    DraftQuestionsResponse,
    DraftAnalyzeRequest,
    DraftAnalyzeResponse,
)
from datetime import UTC, datetime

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


def get_questions(
    db: Session,
    owner_id: UUID,
    design_id: UUID,
    body: QuestionsRequest | DraftQuestionsRequest,
) -> QuestionsResponse | DraftQuestionsResponse:

    if isinstance(body, DraftQuestionsRequest):
        return get_draft_questions(
            db,
            owner_id,
            design_id,
            body,
        )

    if body.mode == "conditions":
        return _get_condition_question(
            db,
            owner_id,
            design_id,
            body,
        )

    return _issue_lifestyle_questions(
        db,
        owner_id,
        design_id,
        body,
    )


def _get_condition_question(db: Session, owner_id: UUID, design_id: UUID, body: QuestionsRequest) -> QuestionsResponse:
    design = _lifestyle_draft(db, owner_id, design_id)
    if body.revision_id is not None or body.answers:
        raise ApiError(422, "INVALID_ANSWERS", "조건 질문은 현재 초안에서 시작해 주세요.")
    question_set_id = _conditions_question_set(design)
    return QuestionsResponse(question_set_id=question_set_id, questions=[Question(
        question_id=uuid5(question_set_id, "conditions"), category="CONDITIONS", options=[],
        prompt="희망 지역, 보증금, 월세, 통근시간 상한, 원하는 주택 유형을 아는 만큼 알려주세요.",
    )])


def _issue_lifestyle_questions(db: Session, owner_id: UUID, design_id: UUID, body: QuestionsRequest) -> QuestionsResponse:
    if uses_v08(db):
        design = v08._load(db, owner_id, design_id, lock=True)
        revision_id = body.revision_id or design.revision_id
        if revision_id is None:
            raise ApiError(422, "INVALID_ANSWERS", "질문을 시작하기 전에 설계를 확정해 주세요.")
        _require_v08_revision(db, design_id, revision_id)
        existing = db.execute(text("""
            SELECT question_set_id,selection_key FROM design.api_question_sets
            WHERE revision_id=:revision AND question_version=:version
        """), {"revision": revision_id, "version": QUESTION_VERSION}).all()
        pending, selection_key = _question_selection(revision_id, existing, body)
        question_id = next((row.question_set_id for row in existing if row.selection_key == selection_key), None)
        if question_id is None:
            question_id = uuid4()
            db.execute(text("""
                INSERT INTO design.api_question_sets(question_set_id,revision_id,question_version,selection_key)
                VALUES (:id,:revision,:version,:selection)
            """), {"id": question_id, "revision": revision_id, "version": QUESTION_VERSION,
                   "selection": selection_key})
        db.commit()
        return QuestionsResponse(question_set_id=question_id, questions=[_question(revision_id, key) for key in pending])

    _lock_active_owner(db, owner_id)
    design = _owned_design(db, owner_id, design_id, for_update=True)
    revision_id = body.revision_id or design.active_revision_id
    if revision_id is None:
        raise ApiError(422, "INVALID_ANSWERS", "질문을 시작하기 전에 설계를 확정해 주세요.")
    _owned_revision(db, design, revision_id)

    existing = list(db.scalars(select(LifestyleQuestionSet).where(
        LifestyleQuestionSet.revision_id == revision_id, LifestyleQuestionSet.question_version == QUESTION_VERSION,
    )))
    pending, selection_key = _question_selection(revision_id, existing, body)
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


def _question_selection(revision_id, existing, body):
    issued = {key for row in existing for key in row.selection_key.split(",") if key}
    prior = _validate_answers(revision_id, issued, body.answers)
    pending = [key for key in TEMPLATES if key not in prior][:body.max_questions]
    return pending, ",".join(key for key in TEMPLATES if key in prior or key in pending)


def _require_v08_revision(db: Session, design_id: UUID, revision_id: UUID):
    if db.scalar(text("""
        SELECT revision_id FROM design.design_revisions WHERE design_id=:design AND revision_id=:revision
    """), {"design": design_id, "revision": revision_id}) is None:
        raise ApiError(404, "DESIGN_NOT_FOUND", "이 설계의 확정본을 찾을 수 없습니다.")


def _v08_question_set(db, owner, design_id, question_id, *, lock=False):
    v08._load(db, owner, design_id, lock=lock)
    row = db.execute(text("""
        SELECT q.revision_id,q.selection_key,q.question_version FROM design.api_question_sets q
        JOIN design.design_revisions r USING(revision_id)
        WHERE r.design_id=:design AND q.question_set_id=:id
    """), {"design": design_id, "id": question_id}).one_or_none()
    if row is None:
        raise ApiError(404, "DESIGN_NOT_FOUND", "이 설계의 질문 세트를 찾을 수 없습니다.")
    return row


def analyze_conditions(db: Session, owner_id: UUID, design_id: UUID, body: AnalyzeConditions) -> ConditionsResponse:
    design = _lifestyle_draft(db, owner_id, design_id)
    _check_draft_version(design, body.version)
    if body.question_set_id != _conditions_question_set(design) or not body.message.strip():
        raise ApiError(422, "INVALID_ANSWERS", "현재 설계 버전에서 조건 질문을 다시 받아 주세요.")
    return ConditionsResponse(version=design.version, extracted_conditions=extract_conditions(body.message))


def _conditions_question_set(design: Design) -> UUID:
    return uuid5(design.design_id, f"conditions-v1:{design.version}")


def analyze_lifestyle(
    db: Session, owner_id: UUID, design_id: UUID, body: AnalyzeRequest, ai: LifestyleAIClient,
) -> AnalyzeResponse:
    is_v08 = uses_v08(db)
    if is_v08:
        question_set = _v08_question_set(db, owner_id, design_id, body.question_set_id)
    else:
        design = _owned_design(db, owner_id, design_id)
        question_set = _question_set_for_design(db, design, body.question_set_id)
    if question_set.question_version != QUESTION_VERSION:
        raise ApiError(422, "INVALID_ANSWERS", "질문을 다시 불러와 주세요.")
    question_keys = question_set.selection_key.split(",")
    answers = _validate_answers(question_set.revision_id, question_keys, body.answers)
    ai_answers = [{"category": TEMPLATES[key].category, "answer": answer} for key, answer in answers.items()]
    db.commit()  # Release the read transaction before calling the provider.
    suggestion = _request_suggestion(ai, ai_answers)

    missing = list(dict.fromkeys(TEMPLATES[key].category for key in question_keys if key not in answers))
    if is_v08:
        bind_actor(db, owner_id)
        _v08_question_set(db, owner_id, design_id, body.question_set_id, lock=True)
        profile_id = uuid4()
        db.execute(text("""
            INSERT INTO design.api_lifestyle_profiles(profile_id,question_set_id,lifestyle_type,model_version)
            VALUES (:id,:question,:type,:model)
        """), {"id": profile_id, "question": body.question_set_id, "type": suggestion.lifestyle_type, "model": ai.model})
        db.commit()
        return AnalyzeResponse(profile_id=profile_id, missing_categories=missing, **suggestion.model_dump())

    _lock_active_owner(db, owner_id)
    design = _owned_design(db, owner_id, design_id)
    _question_set_for_design(db, design, body.question_set_id)
    profile = LifestyleProfile(question_set_id=body.question_set_id,
                               suggestion={**suggestion.model_dump(mode="json"), "missing_categories": missing},
                               model_version=ai.model)
    db.add(profile)
    db.flush()
    result = AnalyzeResponse(profile_id=profile.profile_id, missing_categories=missing, **suggestion.model_dump())
    db.commit()
    return result



def update_weights(
    db: Session,
    owner_id: UUID,
    design_id: UUID,
    body: UpdateWeights,
) -> WeightsResponse:
    if uses_v08(db):
        return _update_v08_weights(db, owner_id, design_id, body)

    _lock_active_owner(db, owner_id)

    design = _owned_design(
        db,
        owner_id,
        design_id,
        for_update=True,
    )

    _check_draft_version(
        design,
        body.version,
    )

    revision = _owned_revision(
        db,
        design,
        body.revision_id,
    )

    # 현재 확정된 설계에만 새로운 가중치를 저장한다.
    if (
        design.active_revision_id != revision.revision_id
        or (
            revision.draft_version is not None
            and revision.draft_version != body.version
        )
    ):
        raise ApiError(
            409,
            "REVISION_CONFLICT",
            "현재 설계를 확정한 후 가중치를 저장해 주세요.",
        )

    if body.lifestyle_profile_id is not None:

        profile = db.get(
            LifestyleProfile,
            body.lifestyle_profile_id,
        )

        question_set = (
            db.get(
                LifestyleQuestionSet,
                profile.question_set_id,
            )
            if profile is not None
            else None
        )

        if (
            question_set is None
            or question_set.revision_id != body.revision_id
        ):
            raise ApiError(
                404,
                "DESIGN_NOT_FOUND",
                "이 설계의 생활 유형 제안을 찾을 수 없습니다.",
            )

    weights = normalize_weights(
        body.weights
    )

    saved_weights = weights.model_dump(
        mode="json"
    )

    previous = db.scalar(
        select(RecommendationWeights)
        .where(
            RecommendationWeights.revision_id
            == body.revision_id,
        )
        .order_by(
            RecommendationWeights.version.desc()
        )
        .limit(1)
    )

    # 동일한 확정 요청은 기존 저장 결과를 재사용한다.
    if (
        previous is not None
        and previous.created_at is not None
        and previous.weights == saved_weights
        and previous.lifestyle_profile_id
        == body.lifestyle_profile_id
    ):
        return WeightsResponse(
            weights=weights,
            version=previous.version,
            weight_id=previous.weight_id,
        )

    item = RecommendationWeights(
        revision_id=body.revision_id,

        version=(
            previous.version + 1
            if previous is not None
            else 1
        ),

        weights=saved_weights,

        lifestyle_profile_id=body.lifestyle_profile_id,

        created_at=datetime.now(UTC),
    )

    db.add(item)
    db.flush()

    result = WeightsResponse(
        weights=weights,
        version=item.version,
        weight_id=item.weight_id,
    )

    db.commit()

    return result



def _update_v08_weights(db: Session, owner: UUID, design_id: UUID, body: UpdateWeights) -> WeightsResponse:
    design = v08._version(db, owner, design_id, body.version)
    _require_v08_revision(db, design_id, body.revision_id)
    if design.revision_id != body.revision_id or design.confirmed_draft_version != body.version:
        raise ApiError(409, "REVISION_CONFLICT", "현재 설계를 확정한 후 가중치를 저장해 주세요.")
    params = {"revision": body.revision_id, "profile": body.lifestyle_profile_id}
    if body.lifestyle_profile_id is not None and db.scalar(text("""
        SELECT p.profile_id FROM design.api_lifestyle_profiles p JOIN design.api_question_sets q USING(question_set_id)
        WHERE p.profile_id=:profile AND q.revision_id=:revision
    """), params) is None:
        raise ApiError(404, "DESIGN_NOT_FOUND", "이 설계의 생활 유형 제안을 찾을 수 없습니다.")
    weights = normalize_weights(body.weights)
    saved = weights.model_dump(mode="json")
    previous = db.execute(text("""
        SELECT weight_id,version,weights,lifestyle_profile_id FROM design.api_preference_weights
        WHERE revision_id=:revision ORDER BY version DESC LIMIT 1
    """), params).one_or_none()
    if previous is not None and previous.weights == saved and previous.lifestyle_profile_id == body.lifestyle_profile_id:
        return WeightsResponse(weights=weights, version=previous.version, weight_id=previous.weight_id)
    version = previous.version + 1 if previous is not None else 1
    weight_id = uuid4()
    db.execute(text("""
        INSERT INTO design.api_preference_weights(weight_id,revision_id,lifestyle_profile_id,weights,version)
        VALUES (:id,:revision,:profile,CAST(:weights AS jsonb),:version)
    """), params | {"id": weight_id, "weights": dumps(saved), "version": version})
    db.commit()
    return WeightsResponse(weights=weights, version=version, weight_id=weight_id)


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


def draft_question_set_id(design: Design) -> UUID:
    """설계 ID와 현재 버전에 연결된 질문 세트 ID를 생성한다."""

    return uuid5(
        design.design_id,
        f"draft:{QUESTION_VERSION}:{design.version}",
    )


def _lifestyle_draft(db: Session, owner_id: UUID, design_id: UUID, *, lock: bool = False) -> Design:
    if uses_v08(db):
        return v08_revisions._draft(v08._load(db, owner_id, design_id, lock=lock))
    return _owned_design(db, owner_id, design_id, for_update=lock)


def get_draft_questions(
    db: Session,
    owner_id: UUID,
    design_id: UUID,
    body: DraftQuestionsRequest,
) -> DraftQuestionsResponse:
    """설계 확정 없이 생활 유형 질문을 제공한다."""

    design = _lifestyle_draft(
        db,
        owner_id,
        design_id,
    )

    _check_draft_version(
        design,
        body.version,
    )

    question_set_id = draft_question_set_id(
        design
    )

    prior = _validate_answers(
        question_set_id,
        list(TEMPLATES),
        body.answers,
    )

    pending = [
        key
        for key in TEMPLATES
        if key not in prior
    ][:body.max_questions]

    return DraftQuestionsResponse(
        version=design.version,
        question_set_id=question_set_id,
        questions=[
            _question(question_set_id, key)
            for key in pending
        ],
    )


def analyze_draft_lifestyle(
    db: Session,
    owner_id: UUID,
    design_id: UUID,
    body: DraftAnalyzeRequest,
    ai: LifestyleAIClient,
) -> DraftAnalyzeResponse:
    """현재 설계 초안을 기반으로 미확정 가중치를 제안한다."""

    design = _lifestyle_draft(
        db,
        owner_id,
        design_id,
    )

    _check_draft_version(
        design,
        body.version,
    )

    expected_id = draft_question_set_id(
        design
    )

    if body.question_set_id != expected_id:
        raise ApiError(
            422,
            "INVALID_ANSWERS",
            "현재 설계 버전에서 질문을 다시 받아 주세요.",
        )

    answers = _validate_answers(
        expected_id,
        list(TEMPLATES),
        body.answers,
    )

    ai_answers = [
        {
            "category": TEMPLATES[key].category,
            "answer": answer,
        }
        for key, answer in answers.items()
    ]

    # 모델 호출 전 DB 트랜잭션을 종료한다.
    db.rollback()

    suggestion = _request_suggestion(
        ai,
        ai_answers,
    )

    # 모델 응답 대기 중 설계가 변경됐는지 다시 확인한다.
    if uses_v08(db):
        bind_actor(db, owner_id)
    else:
        _lock_active_owner(db, owner_id)

    design = _lifestyle_draft(
        db,
        owner_id,
        design_id,
        lock=True,
    )

    _check_draft_version(
        design,
        body.version,
    )

    missing = list(dict.fromkeys(
        TEMPLATES[key].category
        for key in TEMPLATES
        if key not in answers
    ))

    result = DraftAnalyzeResponse(
        version=design.version,
        missing_categories=missing,
        **suggestion.model_dump(),
    )

    # 초안 분석은 확정 프로필이나 가중치를 생성하지 않는다.
    db.rollback()

    return result
