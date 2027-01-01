from json import dumps
from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session

from ...api.errors import ApiError
from ..designs.lifestyle_group_presets import LIFESTYLE_GROUP_PRESETS
from ..recommendations.v08 import _recommendation_release
from .workflow_schemas import ApprovedWeights, PriorityOrder, WorkflowState


def upper_weights(order: PriorityOrder) -> dict:
    return dict(zip(order, (0.50, 0.30, 0.20), strict=True))


def _approved_preset(db: Session, kind: str, release):
    if release.mode == "LIVE" and not release.catalog:
        raise ApiError(503, "PRESET_UNAVAILABLE", "추천 판본의 시설 카탈로그를 확인할 수 없습니다.")
    groups = LIFESTYLE_GROUP_PRESETS[kind]
    preset = db.execute(text("""
        SELECT preset_version,group_weights,facility_weights,rule_version,catalog_version
        FROM ref.lifestyle_presets p
        WHERE p.lifestyle_type=:kind AND p.source_mode=:mode
          AND (CAST(:catalog AS text) IS NULL OR p.catalog_version=:catalog)
          AND NOT EXISTS (
              SELECT FROM jsonb_each_text(CAST(:groups AS jsonb)) g
              WHERE p.group_weights->>g.key IS NULL
                 OR abs((p.group_weights->>g.key)::numeric-g.value::numeric)>0.000001
          )
        ORDER BY p.approved_at DESC NULLS LAST,p.preset_version DESC LIMIT 1
    """), {"kind": kind, "mode": release.mode, "catalog": release.catalog, "groups": dumps(groups)}).one_or_none()
    if preset is None:
        raise ApiError(503, "PRESET_UNAVAILABLE", "추천 판본에 맞는 승인 생활유형 프리셋을 찾을 수 없습니다.")
    return preset


def _confirm_input(db: Session, params: dict, state: WorkflowState) -> UUID:
    order = state.priority_order
    classification = state.classification
    inputs = params | {
        "housing_rank": order.index("housing") + 1,
        "commute_rank": order.index("commute") + 1,
        "facility_rank": order.index("life") + 1,
    }
    input_id = db.scalar(text("""
        INSERT INTO design.preference_inputs(design_id,draft_version,housing_cost_rank,commute_rank,facility_rank)
        VALUES (:design,:version,:housing_rank,:commute_rank,:facility_rank)
        ON CONFLICT (design_id,draft_version) DO NOTHING RETURNING input_id
    """), inputs)
    if input_id is None:
        raise ApiError(409, "REVISION_CONFLICT", "이 설계 버전의 선호가 이미 확정 또는 입력 중입니다.")
    db.execute(text("""
        UPDATE design.preference_inputs SET review_state='READY',lifestyle_keywords=:words,evidence_message_ids=:ids
        WHERE input_id=:input
    """), {"input": input_id, "words": state.lifestyle_keywords, "ids": state.evidence_message_ids})
    db.execute(text("""
        UPDATE design.preference_inputs SET review_state='INFERRED',inferred_lifestyle_type=:kind,
            model_version=:model,inferred_description=:description,rationale=:rationale WHERE input_id=:input
    """), {"input": input_id, "kind": classification.inferred_lifestyle_type, "model": classification.model_version,
           "description": classification.description, "rationale": classification.rationale})
    db.execute(text("""
        UPDATE design.preference_inputs SET review_state='CONFIRMED',final_lifestyle_type=:kind,
            final_description=:description WHERE input_id=:input
    """), {"input": input_id, "kind": state.final_lifestyle_type,
           "description": state.override_description or classification.description})
    return input_id


def _lock_weight_revision(db: Session, chat, state: WorkflowState):
    revision = db.execute(text("""
        SELECT r.revision_id,d.draft_version FROM design.designs d JOIN design.design_revisions r USING(design_id)
        JOIN design.design_results c ON c.calculation_id=r.calculation_id AND c.draft_version=d.draft_version
        WHERE d.design_id=:design AND d.user_id=:owner
          AND r.longitude IS NOT NULL AND r.latitude IS NOT NULL AND r.commute_limit_min IS NOT NULL
          AND r.rent_limit_won=:rent
        ORDER BY r.revision_no DESC LIMIT 1 FOR UPDATE OF d
    """), {"design": chat.design_id, "owner": chat.user_id, "rent": state.confirmed_rent_won}).one_or_none()
    if revision is None or revision.draft_version != state.market.version:
        raise ApiError(422, "INVALID_REVISION", "시장 비교와 같은 설계 버전을 먼저 확정해 주세요.")
    return revision


def _insert_confirmed_weight(db: Session, revision_id: UUID, input_id: UUID, state: WorkflowState, preset, upper) -> UUID:
    return db.scalar(text("""
        INSERT INTO design.preference_weights(revision_id,input_id,version,housing_cost_weight,commute_weight,
            facility_weight,lifestyle_type,preset_version,classifier_version,facility_weights,rule_version,catalog_version)
        SELECT :revision,:input,coalesce(max(version),0)+1,:housing,:commute,:life,
            :kind,:preset,:classifier,CAST(:facilities AS jsonb),:rule,:catalog
        FROM design.preference_weights WHERE revision_id=:revision RETURNING weight_id
    """), {"revision": revision_id, "input": input_id, **upper, "kind": state.final_lifestyle_type,
           "preset": preset.preset_version, "classifier": state.classification.model_version,
           "facilities": dumps(preset.facility_weights), "rule": preset.rule_version, "catalog": preset.catalog_version})


def _record_workflow_weight(db: Session, chat, state: WorkflowState, workflow_version: int, release_id: int,
                            preset, weight_id: UUID, upper) -> None:
    group_catalog = db.scalar(text("""
        SELECT jsonb_object_agg(group_code,codes) FROM (
            SELECT group_code,jsonb_agg(code ORDER BY code) AS codes FROM ref.facility_catalog
            WHERE catalog_version=:catalog GROUP BY group_code
        ) AS groups
    """), {"catalog": preset.catalog_version})
    db.execute(text("""
        INSERT INTO design.api_workflow_weights(weight_id,session_id,workflow_version,context_version,release_id,
                                                evidence_seq,request_context)
        VALUES (:weight,:chat,:version,:context,:release,:seq,CAST(:request_context AS jsonb))
    """), {"weight": weight_id, "chat": chat.chat_id, "version": workflow_version,
           "context": chat.context_version, "release": release_id, "seq": chat.last_turn,
           "request_context": dumps({"priority_order": state.priority_order, "upper_weights": upper,
                                     "infra_group_weights": preset.group_weights,
                                     "group_catalog": group_catalog, "weight_version": str(weight_id),
                                     "inference_metadata": state.classification.model_dump(include={
                                         "inference_method", "model_id", "model_version", "prompt_version",
                                     }),
                                     "low_cost_search_requested": state.budget_choice == "SEARCH_LOW_COST",
                                     "economy_first_requested": state.budget_choice == "PRIORITIZE_HOUSING"})})


def confirm_weights(db: Session, chat, state: WorkflowState, workflow_version: int) -> ApprovedWeights:
    release, _ = _recommendation_release(db)
    if release.release_id != state.release_id:
        raise ApiError(409, "MARKET_RELEASE_CHANGED", "시장 비교 데이터가 변경되었습니다. 다시 비교해 주세요.")
    preset = _approved_preset(db, state.final_lifestyle_type, release)
    revision = _lock_weight_revision(db, chat, state)
    input_id = _confirm_input(db, {"design": chat.design_id, "version": revision.draft_version}, state)
    upper = upper_weights(state.priority_order)
    weight_id = _insert_confirmed_weight(db, revision.revision_id, input_id, state, preset, upper)
    _record_workflow_weight(db, chat, state, workflow_version, release.release_id, preset, weight_id, upper)
    return ApprovedWeights(weight_id=weight_id, revision_id=revision.revision_id, upper_weights=upper,
                           infra_group_weights=preset.group_weights, weight_rule_version=preset.rule_version,
                           preset_version=preset.preset_version, facility_catalog_version=preset.catalog_version)
