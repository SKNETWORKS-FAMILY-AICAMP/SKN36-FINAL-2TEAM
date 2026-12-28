from typing import TypedDict

from pydantic import ValidationError

from ...api.errors import ApiError
from ..designs.condition_extraction import extract_conditions
from ..designs.location import validate_location
from ..designs.schemas import Location
from ..regions.fixtures import DISTRICTS
from .privacy import mask_personal_text
from .schemas import ChatContext, ContextPatch, DraftHousing, DraftInput, ItemStatus


class ContextEntry(TypedDict):
    status: ItemStatus
    value: object


GROUP_FIELDS = {"housing": DraftHousing.model_fields, "location": Location.model_fields}
ITEM_KEYS = set(DraftInput.model_fields).difference(GROUP_FIELDS) | {
    f"{group}.{name}" for group, fields in GROUP_FIELDS.items() for name in fields
}
CONDITION_LABELS = {
    "location.region_selections": "희망 지역", "housing.max_deposit": "보증금 상한",
    "housing.rent_limit_won": "월세 상한", "location.max_commute_minutes": "통근시간 상한",
    "housing.housing_types": "주택 유형",
}


def context_data(entries: dict[str, ContextEntry], version: int) -> ChatContext:
    values = {}
    for key, entry in entries.items():
        if entry["status"] == "DELETED":
            continue
        group, separator, field = key.partition(".")
        if separator:
            values.setdefault(group, {})[field] = entry["value"]
        else:
            values[key] = entry["value"]
    return ChatContext(values=DraftInput.model_validate(values), version=version,
                       item_statuses={key: entry["status"] for key, entry in entries.items()})


def patch_entries(current: dict[str, ContextEntry], body: ContextPatch) -> dict[str, ContextEntry]:
    changes = _flatten_patch(body.values)
    explicit = body.item_statuses
    updated = current.copy()
    for key in dict.fromkeys((*changes, *explicit)):
        if key not in ITEM_KEYS:
            raise _invalid_context()
        previous = current.get(key)
        value = changes.get(key, previous["value"] if previous else None)
        status = explicit.get(key)
        if status == "DELETED" or (key in changes and value is None and status is None):
            if status == "DELETED" and key in changes and changes[key] is not None:
                raise _invalid_context()
            updated[key] = {"status": "DELETED", "value": None}
        elif value is None:
            raise _invalid_context()
        elif status is not None:
            updated[key] = {"status": status, "value": value}
        elif previous is None or value != previous["value"]:
            updated[key] = {"status": "SUGGESTED", "value": value}
    _validate_values(updated)
    return updated


def _flatten_patch(values: DraftInput) -> dict:
    flattened = {}
    for key, value in values.model_dump(mode="json", exclude_unset=True).items():
        if key in GROUP_FIELDS:
            fields = dict.fromkeys(GROUP_FIELDS[key]) if value is None else value
            flattened.update({f"{key}.{field}": item for field, item in fields.items()})
        else:
            flattened[key] = value
    if isinstance(name := flattened.get("location.destination_name"), str):
        flattened["location.destination_name"] = mask_personal_text(name)
    return flattened


def _validate_values(entries: dict[str, ContextEntry]) -> None:
    try:
        values = context_data(entries, 1).values
    except ValidationError:
        raise _invalid_context() from None
    housing = values.housing
    if housing and any(low is not None and high is not None and low > high for low, high in (
        (housing.min_deposit, housing.max_deposit), (housing.min_area_m2, housing.max_area_m2),
    )):
        raise _invalid_context()
    if values.location is not None:
        try:
            validate_location(values.location)
        except ApiError:
            raise _invalid_context() from None


def _invalid_context() -> ApiError:
    return ApiError(422, "INVALID_INPUT", "수정할 핵심 정보의 항목, 값 및 상태를 확인해 주세요.")


def suggest_entries(current: dict[str, ContextEntry], message: str) -> tuple[dict[str, ContextEntry], list[str]]:
    extracted = extract_conditions(message)
    suggested = {
        "location.region_selections": _region_selections(extracted.region_names),
        "housing.max_deposit": extracted.deposit_won, "housing.rent_limit_won": extracted.monthly_rent_won,
        "housing.housing_types": extracted.housing_types, "location.max_commute_minutes": extracted.commute_limit_min,
    }
    updated = current.copy()
    for key, value in suggested.items():
        if value is None or value == [] or current.get(key, {}).get("status") in {"CONFIRMED", "DELETED"}:
            continue
        minimum = updated.get("housing.min_deposit", {}).get("value")
        if key == "housing.max_deposit" and minimum is not None and value < minimum:
            continue
        updated[key] = {"status": "SUGGESTED", "value": value}
    missing = [label for key, label in CONDITION_LABELS.items() if key not in updated]
    return updated, missing


def _region_selections(names: list[str]) -> list[dict[str, str]]:
    matches = {}
    for code, name, dongs in DISTRICTS:
        matches.setdefault(name, []).append({"region_level": "SIGUNGU", "region_code": code})
        for dong_code, dong_name in dongs:
            matches.setdefault(dong_name, []).append({"region_level": "ADMIN_DONG", "region_code": dong_code})
    if any(len(matches.get(name, ())) != 1 for name in names):
        return []
    return [matches[name][0] for name in names]
