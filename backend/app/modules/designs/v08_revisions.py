from json import dumps
from uuid import UUID, uuid4

import jwt
from sqlalchemy import text
from sqlalchemy.orm import Session

from ...api.errors import ApiError
from . import service, v08
from .budget_limit_schemas import BudgetLimitCalculationResponse
from .models import Design, DesignCalculation
from .revision_validation import validate_budget_overrun, validate_revision_conditions
from .schemas import CalculationResponse, DesignRevisionData, DesignRevisionList


def _draft(row) -> Design:
    data = v08._data(row).model_dump()
    expenses = [item.model_dump() for item in v08._expenses(row)]
    if row.expense_total_won is not None:
        expenses = [{"category": service.DIRECT_TOTAL_CATEGORY, "monthly_amount": row.expense_total_won}]
    location, housing = v08._location(row), v08._housing(row)
    return Design(**data, expenses=expenses, location=location.model_dump(exclude_none=True) if location else None,
                  housing=housing.model_dump(exclude_none=True) if housing else None)


def _latest(db: Session, design_id: UUID, version: int):
    return db.execute(text("""
        SELECT calculation_id, api_snapshot FROM design.design_results
        WHERE design_id=:id AND draft_version=:version ORDER BY created_at DESC, calculation_id DESC LIMIT 1
    """), {"id": design_id, "version": version}).one_or_none()


def _store(db: Session, design_id: UUID, draft: Design, snapshot: dict, amounts: dict, expenses: dict) -> UUID:
    previous = _latest(db, design_id, draft.version)
    if previous is not None and previous.api_snapshot == snapshot:
        return previous.calculation_id
    calc_id = uuid4()
    total = expenses.get(service.DIRECT_TOTAL_CATEGORY)
    mode = "TOTAL" if total is not None else "ITEMS" if expenses else "UNKNOWN"
    rent_limit = amounts["rent_limit"] if mode != "UNKNOWN" and draft.savings_goal_won is not None else None
    db.execute(text("""
        INSERT INTO design.design_results(calculation_id,design_id,draft_version,income_type,
            monthly_income_won,savings_goal_won,assets_won,emergency_reserve_won,expense_mode,total_input_won,
            formula_version,calculated_deposit_limit_won,calculated_rent_limit_won,
            initial_cost_won,before_savings_won,after_savings_won,shortfall_won,api_snapshot)
        VALUES (:key,:design,:version,:income_type,:income,:savings,:assets,:reserve,:mode,:total,
            :formula,:deposit_limit,:rent_limit,:initial,:before,:after,:shortfall,CAST(:snapshot AS jsonb))
    """), amounts | {"key": calc_id, "design": design_id, "version": draft.version,
                      "income_type": draft.income_type or "UNKNOWN", "income": draft.monthly_income,
                      "savings": draft.savings_goal_won, "assets": draft.assets, "reserve": draft.emergency_reserve_won,
                      "mode": mode, "total": total, "formula": snapshot["formula_version"], "rent_limit": rent_limit,
                      "snapshot": dumps(snapshot)})
    if mode == "ITEMS":
        db.execute(text("""
            INSERT INTO design.expense_items(calculation_id,category,monthly_won) VALUES (:key,:category,:amount)
        """), [{"key": calc_id, "category": key, "amount": value} for key, value in expenses.items()])
    return calc_id


def calculate_design(db: Session, owner: UUID, design_id: UUID, body, *, provider=None):
    draft = _draft(v08._version(db, owner, design_id, body.version))
    expenses = service._recorded_expenses(draft)
    if body.mode == "LIMITS":
        payload, result = service.calculate_limits_preview(draft, body, provider)
        saved = {"mode": "LIMITS", "budget_input": payload.model_dump(mode="json")}
        formula, source = result.formula_version, "NO_EXTERNAL_DATA"
        amounts = {"rent_limit": result.calculated_rent_limit_won, "deposit_limit": result.calculated_deposit_limit_won,
                   "initial": payload.initial_cost_won, "before": None, "after": result.raw_monthly_surplus_won,
                   "shortfall": result.initial_funding_shortfall_won}
        response_type = BudgetLimitCalculationResponse
    else:
        inputs, result = service.calculate_budget_preview(draft, body, expenses)
        saved = service._calculation_snapshot_input(draft, inputs, body.other_initial_cost_won)
        saved["breakdown_confirmed"] = body.breakdown_confirmed
        formula, source = service.FORMULA_VERSION, service.DATA_VERSION
        amounts = {"rent_limit": result.available_monthly_rent, "deposit_limit": result.max_deposit,
                   "initial": result.initial_cost, "before": result.monthly_balance_before_rent_won,
                   "after": result.monthly_balance_after_rent_won, "shortfall": result.shortfall_won}
        response_type = CalculationResponse
    snapshot = {"input": saved, "calculation": result.model_dump(mode="json"), "data_version": source,
                "formula_version": formula}
    calculation_id = _store(db, design_id, draft, snapshot, amounts, expenses)
    db.commit()
    return response_type(calculation_id=calculation_id, calculation=result, data_version=source, formula_version=formula)


REVISION_QUERY = """
    SELECT r.revision_id,r.design_id,r.revision_no,r.confirmed_at,r.budget_overrun_confirmed,
           CASE WHEN jsonb_typeof(c.api_snapshot->'input')='object'
                  AND jsonb_typeof(c.api_snapshot->'calculation')='object'
                  AND jsonb_typeof(c.api_snapshot->'data_version')='string'
                THEN c.api_snapshot ELSE a.snapshot END AS api_snapshot,
           c.draft_version,c.formula_version,c.calculation_id,
           r.age_band,r.destination_name,r.preferred_dongs,r.selected_gu_codes,r.selected_dong_codes,
           r.longitude,r.latitude,r.commute_limit_min,r.min_deposit_won,r.max_deposit_won,r.rent_limit_won,
           r.housing_types,r.area_min_m2,r.area_max_m2,c.assets_won,c.monthly_income_won,c.income_type,
           c.savings_goal_won,c.emergency_reserve_won,c.calculated_rent_limit_won,c.calculated_deposit_limit_won,
           c.initial_cost_won,c.shortfall_won,r.monthly_expenses_total_won,c.expense_mode,
           (SELECT jsonb_agg(jsonb_build_object('category',e.category,'monthly_amount',e.monthly_won)
                             ORDER BY e.category) FROM design.expense_items e
            WHERE e.calculation_id=c.calculation_id) AS saved_expenses
    FROM design.design_revisions r JOIN design.design_results c USING(calculation_id)
    LEFT JOIN design.api_revision_archive a USING(revision_id)
    WHERE r.design_id=:design
"""


def _response(row) -> DesignRevisionData:
    saved = row.api_snapshot if row.api_snapshot is not None else _native_snapshot(row)
    confirmed = row.budget_overrun_confirmed
    if confirmed is None:
        confirmed = saved["input"].get("budget_overrun_confirmed")
    return DesignRevisionData(
        revision_id=row.revision_id, design_id=row.design_id, revision_no=row.revision_no,
        input=saved["input"] | {"budget_overrun_confirmed": confirmed},
        calculation=saved["calculation"], data_version=saved["data_version"], formula_version=row.formula_version,
        created_at=row.confirmed_at,
    )


def _native_snapshot(row) -> dict:
    dongs = row.selected_dong_codes if row.selected_dong_codes is not None else row.preferred_dongs
    selections = [{"region_level": "SIGUNGU", "region_code": code} for code in (row.selected_gu_codes or [])]
    band, detail = v08.public_age_bands(v08.AGE_FROM_DB.get(row.age_band))
    return {
        "input": {
            "design_id": str(row.design_id), "version": row.draft_version, "assets": row.assets_won,
            "monthly_income": row.monthly_income_won, "income_type": row.income_type,
            "savings_goal_won": row.savings_goal_won, "emergency_reserve_won": row.emergency_reserve_won,
            "profile": {"age_band": band, "age_band_detail": detail} if band else None,
            "expenses": (row.saved_expenses if row.expense_mode == "ITEMS" else
                         [{"category": service.DIRECT_TOTAL_CATEGORY, "monthly_amount": row.monthly_expenses_total_won}]),
            "location": {"destination_name": row.destination_name, "selected_dong_ids": dongs,
                         "region_selections": selections, "max_commute_minutes": row.commute_limit_min,
                         "destination": {"longitude": float(row.longitude), "latitude": float(row.latitude)}},
            "housing": {"min_deposit": row.min_deposit_won, "max_deposit": row.max_deposit_won,
                        "housing_types": row.housing_types, "rent_limit_won": row.rent_limit_won,
                        "min_area_m2": float(row.area_min_m2) if row.area_min_m2 is not None else None,
                        "max_area_m2": float(row.area_max_m2) if row.area_max_m2 is not None else None},
        },
        "calculation": {
            "available_monthly_rent": row.calculated_rent_limit_won, "max_deposit": row.calculated_deposit_limit_won,
            "initial_cost": row.initial_cost_won, "shortfall_won": row.shortfall_won,
            "warnings": ["이전 확정판에서 확인할 수 있는 저장 항목만 제공됩니다."],
        },
        "data_version": "v08-native-revision",
    }


def active_revision(db: Session, design_id: UUID, revision_id: UUID) -> DesignRevisionData:
    return _response(db.execute(text(REVISION_QUERY + " AND r.revision_id=:revision"),
                                {"design": design_id, "revision": revision_id}).one())


def list_revisions(db: Session, owner: UUID, design_id: UUID, limit: int, cursor: str | None, secret: str):
    v08._load(db, owner, design_id)
    params = {"design": design_id, "limit": limit + 1}
    predicate = ""
    if cursor is not None:
        params["before"] = service._decode_revision_cursor(cursor, owner, design_id, secret)
        predicate = " AND r.revision_no<:before"
    rows = db.execute(text(REVISION_QUERY + predicate + " ORDER BY r.revision_no DESC LIMIT :limit"), params).all()
    token = None
    if len(rows) > limit:
        token = jwt.encode({"aud": service.REVISION_CURSOR_AUDIENCE, "sub": str(owner), "design_id": str(design_id),
                            "revision_no": rows[limit - 1].revision_no}, secret, algorithm="HS256")
    return DesignRevisionList(items=[_response(row) for row in rows[:limit]], next_cursor=token)


def confirm_design_revision(db: Session, owner: UUID, design_id: UUID, body):
    row = v08._load(db, owner, design_id, lock=True)
    existing = db.execute(text(REVISION_QUERY + " AND r.calculation_id=:id"),
                          {"design": design_id, "id": body.calculation_id}).one_or_none()
    if existing is not None and existing.draft_version == body.version:
        return _response(existing)
    draft = _draft(row)
    service._check_draft_version(draft, body.version)
    calc = _latest(db, design_id, body.version)
    if calc is None or calc.api_snapshot is None or calc.api_snapshot["input"].get("mode") == "LIMITS":
        raise ApiError(422, "INCOMPLETE_DESIGN", "최종 주거 조건으로 다시 계산해 주세요.")
    if calc.calculation_id != body.calculation_id:
        raise ApiError(409, "VERSION_CONFLICT", "최신 계산 결과를 확인해 주세요.")
    snapshot = DesignCalculation(input=calc.api_snapshot["input"], calculation=calc.api_snapshot["calculation"])
    expenses = service._recorded_expenses(draft)
    missing = [] if expenses and snapshot.input.get("breakdown_confirmed") is True else service._missing_expenses(expenses)
    validate_revision_conditions(draft, snapshot, missing_expenses=missing)
    validate_budget_overrun(snapshot, confirmed=body.budget_overrun_confirmed)
    if not row.destination_name:
        raise ApiError(422, "INCOMPLETE_DESIGN", "V08 확정 설계에는 목적지 이름을 입력해 주세요.")
    revision = uuid4()
    db.execute(text("""
        INSERT INTO design.design_revisions(revision_id,design_id,calculation_id,revision_no,monthly_expenses_total_won,
            age_band,destination_name,preferred_dongs,min_deposit_won,max_deposit_won,rent_limit_won,housing_types,
            area_min_m2,area_max_m2,longitude,latitude,commute_limit_min,selected_gu_codes,selected_dong_codes,
            budget_overrun_confirmed)
        VALUES (:revision,:design,:calculation,coalesce((SELECT max(revision_no) FROM design.design_revisions
            WHERE design_id=:design),0)+1,:expense,:age_band,:destination_name,:preferred,:min_deposit_won,
            :max_deposit_won,:rent_limit_won,:housing_codes,:area_min_m2,:area_max_m2,:destination_lon,
            :destination_lat,:max_commute_minutes,:gu_codes,:dong_codes,:confirmed)
    """), dict(row._mapping) | {"revision": revision, "design": design_id, "calculation": calc.calculation_id,
                                "expense": sum(expenses.values()), "preferred": row.dong_codes or [],
                                "confirmed": body.budget_overrun_confirmed})
    result = active_revision(db, design_id, revision)
    db.commit()
    return result
