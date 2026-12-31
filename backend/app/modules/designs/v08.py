from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from ...api.errors import ApiError
from ..account.schemas import ProfileFields
from ..account.service import public_age_bands, update_stored_age_band
from . import service
from .schemas import (
    DesignData, DesignDetail, DesignList, DesignListItem, Expense, ExpensesResponse, Housing, HousingResponse,
    Location, LocationResponse, MissingExpensesResponse,
)


AGE_TO_DB = {"20-24": "19-24", "25-29": "25-29", "30-34": "30-34", "35-39": "35-39", "40_PLUS": "40+"}
AGE_FROM_DB = {value: key for key, value in AGE_TO_DB.items()}
DESIGN_SELECT = """
    SELECT d.*, r.revision_id, r.draft_version AS confirmed_draft_version
    FROM design.designs d
    LEFT JOIN LATERAL (
        SELECT v.revision_id, c.draft_version FROM design.design_revisions v
        JOIN design.design_results c USING(calculation_id)
        WHERE v.design_id=d.design_id ORDER BY v.revision_no DESC LIMIT 1
    ) r ON true
"""
AMOUNTS = {"assets": "assets_won", "monthly_income": "monthly_income_won",
           "emergency_reserve_won": "emergency_reserve_won", "savings_goal_won": "savings_goal_won"}


def _age(profile: ProfileFields | None, stored: str | None = None) -> str | None:
    if profile is None:
        return None
    if profile.household_size is not None or profile.employment_type is not None:
        raise ApiError(422, "DESIGN_PROFILE_UNSUPPORTED", "V08 설계에는 연령대만 저장할 수 있습니다.")
    result = update_stored_age_band(AGE_FROM_DB.get(stored), profile)
    if result is not None and result not in AGE_TO_DB:
        raise ApiError(422, "DESIGN_AGE_UNSUPPORTED", "V08에서 지원하는 연령 상세 구분을 보내 주세요.")
    return AGE_TO_DB.get(result)


def _load(db: Session, owner: UUID, design_id: UUID, lock: bool = False):
    row = db.execute(text(DESIGN_SELECT + " WHERE d.user_id=:owner AND d.design_id=:id"
                          + (" FOR UPDATE OF d" if lock else "")), {"owner": owner, "id": design_id}).one_or_none()
    if row is None:
        raise ApiError(404, "DESIGN_NOT_FOUND", "설계를 찾을 수 없습니다.")
    return row


def _data(row) -> DesignData:
    band, detail = public_age_bands(AGE_FROM_DB.get(row.age_band))
    profile = ProfileFields(age_band=band, age_band_detail=detail) if band is not None or detail is not None else None
    current = row.confirmed_draft_version == row.draft_version
    return DesignData(design_id=row.design_id, title=row.title or "독립 설계", assets=row.assets_won,
                      monthly_income=row.monthly_income_won, income_type=row.income_type, profile=profile,
                      emergency_reserve_won=row.emergency_reserve_won, savings_goal_won=row.savings_goal_won,
                      version=row.draft_version, status="CONFIRMED" if current else "DRAFT",
                      calculation_stale=row.revision_id is not None and not current, updated_at=row.updated_at)


def create_design(db: Session, owner: UUID, body) -> DesignData:
    service._validate_amounts(body.assets, body.monthly_income)
    design_id = uuid4()
    age = (_age(body.profile) if "profile" in body.model_fields_set else
           db.scalar(text("SELECT age_band FROM auth.users WHERE user_id=:owner"), {"owner": owner}))
    db.execute(text("""
        INSERT INTO design.designs(design_id,user_id,title,assets_won,monthly_income_won,income_type,age_band)
        VALUES (:id,:owner,:title,:assets,:income,:income_type,:age)
    """), {"id": design_id, "owner": owner, "title": body.title, "assets": body.assets,
           "income": body.monthly_income, "income_type": body.income_type, "age": age})
    result = _data(_load(db, owner, design_id))
    db.commit()
    return result


def list_designs(db: Session, owner: UUID, limit: int, cursor: str | None, secret: str) -> DesignList:
    params = {"owner": owner, "limit": limit + 1}
    where = " WHERE d.user_id=:owner"
    if cursor is not None:
        params["before"], params["id"] = service._decode_cursor(cursor, owner, secret)
        where += " AND (d.updated_at,d.design_id)<(:before,:id)"
    rows = db.execute(text(DESIGN_SELECT + where + " ORDER BY d.updated_at DESC,d.design_id DESC LIMIT :limit"),
                      params).all()
    items = [DesignListItem(**_data(row).model_dump(), active_revision_id=row.revision_id) for row in rows[:limit]]
    return DesignList(items=items, next_cursor=service._encode_cursor(items[-1], owner, secret) if len(rows) > limit else None)


def _expenses(row) -> list[Expense]:
    return [Expense(category=code, monthly_amount=amount)
            for code, amount in zip(row.expense_codes or (), row.expense_amounts or (), strict=True)]


def _location(row) -> Location | None:
    if not any((row.destination_name, row.destination_lon is not None, row.gu_codes, row.dong_codes, row.max_commute_minutes)):
        return None
    regions = [{"region_level": "SIGUNGU", "region_code": value} for value in row.gu_codes or ()]
    regions.extend({"region_level": "ADMIN_DONG", "region_code": value} for value in row.dong_codes or ())
    return Location(
        destination_name=row.destination_name, max_commute_minutes=row.max_commute_minutes,
        region_selections=regions or None, selected_dong_ids=row.dong_codes,
        destination={"longitude": float(row.destination_lon), "latitude": float(row.destination_lat)}
        if row.destination_lon is not None else None,
    )


def _housing(row) -> Housing | None:
    if row.max_deposit_won is None or not row.housing_codes:
        return None
    return Housing(min_deposit=row.min_deposit_won or 0, max_deposit=row.max_deposit_won,
                   housing_types=row.housing_codes, min_area_m2=row.area_min_m2,
                   max_area_m2=row.area_max_m2, rent_limit_won=row.rent_limit_won)


def get_design(db: Session, owner: UUID, design_id: UUID) -> DesignDetail:
    row = _load(db, owner, design_id)
    from .v08_revisions import active_revision
    location, housing = _location(row), _housing(row)
    extra = {}
    if location is not None:
        extra["location"] = location
    if housing is not None:
        extra["housing"] = housing
    if row.expense_total_won is not None:
        extra["monthly_expenses_won"] = row.expense_total_won
    revision = active_revision(db, design_id, row.revision_id) if row.revision_id is not None else None
    return DesignDetail(design=_data(row), expenses=_expenses(row), active_revision=revision, **extra)


def _version(db: Session, owner: UUID, design_id: UUID, expected: int):
    row = _load(db, owner, design_id, lock=True)
    if row.draft_version != expected:
        raise ApiError(409, "VERSION_CONFLICT", "최신 설계를 다시 조회해 주세요.")
    return row


def _update(db: Session, owner: UUID, design_id: UUID, values: dict, *, catalog_error: str | None = None) -> None:
    if values:
        # Column names are fixed by the adapters below. Request values are bound separately.
        columns = ", ".join(f"{name}=:{name}" for name in values)
        try:
            db.execute(text("UPDATE design.designs SET draft_version=draft_version+1, " + columns
                            + " WHERE user_id=:owner AND design_id=:id"), values | {"owner": owner, "id": design_id})
        except IntegrityError as exc:
            if catalog_error and getattr(getattr(exc.orig, "diag", None), "message_primary", None) == "invalid draft codes":
                raise ApiError(422, catalog_error, "V08 기준 정보에 등록된 지역·주택 유형을 확인해 주세요.") from None
            raise


def update_design(db: Session, owner: UUID, design_id: UUID, body) -> DesignData:
    row = _version(db, owner, design_id, body.version)
    service._validate_amounts(body.assets, body.monthly_income, body.emergency_reserve_won, body.savings_goal_won)
    changes = {AMOUNTS.get(key, key): val for key, val in body.model_dump(
        exclude_unset=True, exclude={"version", "profile"},
    ).items()}
    if "profile" in body.model_fields_set:
        changes["age_band"] = _age(body.profile, row.age_band)
    _update(db, owner, design_id, changes)
    result = _data(_load(db, owner, design_id))
    db.commit()
    return result


def replace_expenses(db: Session, owner: UUID, design_id: UUID, body) -> ExpensesResponse:
    _version(db, owner, design_id, body.version)
    _, total = service.prepare_expense_records(expenses=body.expenses, monthly_expenses_won=body.monthly_expenses_won)
    expenses = body.expenses or []
    _update(db, owner, design_id, {
        "expense_total_won": body.monthly_expenses_won,
        "expense_codes": [item.category for item in expenses] or None,
        "expense_amounts": [item.monthly_amount for item in expenses] or None,
    })
    result = ExpensesResponse(expenses=expenses, total_won=total, version=body.version + 1,
                              monthly_expenses_won=body.monthly_expenses_won)
    db.commit()
    return result


def set_location(db: Session, owner: UUID, design_id: UUID, body) -> LocationResponse:
    _version(db, owner, design_id, body.version)
    location = service.normalize_design_location(body.location)
    regions = location.region_selections or []
    if any(row.region_level == "LEGAL_DONG" for row in regions):
        raise ApiError(422, "DESIGN_REGION_UNSUPPORTED", "V08 설계는 행정동과 자치구를 저장합니다.")
    dong_codes = list(dict.fromkeys([
        *(location.selected_dong_ids or []),
        *(row.region_code for row in regions if row.region_level == "ADMIN_DONG"),
    ]))
    _update(db, owner, design_id, {
        "destination_name": location.destination_name,
        "destination_lon": location.destination.longitude if location.destination else None,
        "destination_lat": location.destination.latitude if location.destination else None,
        "max_commute_minutes": location.max_commute_minutes,
        "gu_codes": [row.region_code for row in regions if row.region_level == "SIGUNGU"] or None,
        "dong_codes": dong_codes or None,
    }, catalog_error="INVALID_LOCATION")
    db.commit()
    return LocationResponse(location=location, version=body.version + 1)


def set_housing(db: Session, owner: UUID, design_id: UUID, body) -> HousingResponse:
    _version(db, owner, design_id, body.version)
    housing = service.normalize_design_housing(body.housing)
    _update(db, owner, design_id, {
        "min_deposit_won": housing.min_deposit, "max_deposit_won": housing.max_deposit,
        "housing_codes": housing.housing_types, "area_min_m2": housing.min_area_m2, "area_max_m2": housing.max_area_m2,
        "rent_limit_won": housing.rent_limit_won,
    }, catalog_error="INVALID_HOUSING_RANGE")
    db.commit()
    return HousingResponse(housing=housing, version=body.version + 1)


def check_missing_expenses(db: Session, owner: UUID, design_id: UUID) -> MissingExpensesResponse:
    row = _load(db, owner, design_id)
    entries = {expense.category: expense.monthly_amount for expense in _expenses(row)}
    missing = [] if row.expense_total_won is not None else service._missing_expenses(entries)
    return MissingExpensesResponse(missing_categories=missing, is_complete=not missing)
