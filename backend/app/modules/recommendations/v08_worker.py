from json import dumps
from logging import getLogger
from uuid import UUID

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from ...db.v08 import ensure_service_role
from ...api.errors import ApiError


logger = getLogger(__name__)


class Evaluation(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    rows: list[dict] = Field(min_length=1)
    partial: bool = False
    warning_code: str | None = None
    missing_reason: str | None = None
    low_cost_list: list[str] = Field(default_factory=list, max_length=3)


def _ranked_rows(rows: list[dict], revision: dict, api_created: bool) -> list[dict]:
    result = [row | {"lists": []} for row in rows]
    ranked = sorted((row for row in result if row["evaluation_status"] == "RANKED"),
                    key=lambda row: (row["total_rank"], row["dong"]))
    district_dongs = revision.get("selected_dong_codes")
    dongs = set(district_dongs if district_dongs is not None else revision.get("preferred_dongs") or [])
    districts = set(revision.get("selected_gu_codes") or [])
    selected = [row for row in ranked if row["dong"] in dongs or row["dong"][:5] in districts]
    for row in ranked:
        _validate_sample_evidence(row)
    for scope, candidates in (("SEOUL", ranked), ("SELECTED", selected if api_created else [])):
        within = [row for row in candidates if row.get("within_limits") is True]
        for kind, ranked_list in (("DEFAULT", candidates), ("WITHIN_LIMITS", within)):
            for rank, row in enumerate(ranked_list[:3], 1):
                row["lists"].append({"region_scope": scope, "list_type": kind, "list_rank": rank})
    return result


def _validate_sample_evidence(row: dict) -> None:
    details = row["details"]
    counts = details["housing_type_counts"]
    samples = [details["area_excluded_count"], *(point["trade_count"] for point in row["points"])]
    if not isinstance(counts, dict) or any(type(value) is not int or value < 0 for value in [*samples, *counts.values()]):
        raise ValueError("Missing or invalid recommendation sample evidence")


def _evaluation_input(work: dict) -> dict:
    payload = {
        "run": {key: work["run"][key] for key in (
            "release_id", "model_version", "score_version", "representative_method_version",
            "commute_method_version", "commute_reference_time", "source_mode",
        )},
        "revision": {key: work["revision"][key] for key in (
            "min_deposit_won", "max_deposit_won", "rent_limit_won", "housing_types", "area_min_m2", "area_max_m2",
            "longitude", "latitude", "commute_limit_min", "selected_gu_codes", "selected_dong_codes",
        )},
        "weights": {key: work["weights"][key] for key in (
            "housing_cost_weight", "commute_weight", "facility_weight", "lifestyle_type",
            "facility_weights", "catalog_version", "rule_version", "preset_version",
        )},
    }
    if "recommendation_workflow" in work:
        payload["recommendation_workflow"] = {key: value for key, value in work["recommendation_workflow"].items()
                                              if key != "inference_metadata"}
        if work.get("low_cost_policy_version"):
            payload["recommendation_workflow"] = payload["recommendation_workflow"] | {
                "low_cost_policy_version": work["low_cost_policy_version"],
            }
    return payload


def _attach_low_cost_list(rows: list[dict], codes: list[str], work: dict) -> None:
    for row in rows:
        row.get("details", {}).pop("api_low_cost", None)
    if not codes:
        return
    policy = work.get("low_cost_policy_version")
    if not policy or not work.get("recommendation_workflow", {}).get("low_cost_search_requested"):
        raise ValueError("Price list was not approved for this recommendation")
    candidates = {row["dong"]: row["details"] for row in rows if row["evaluation_status"] == "RANKED"}
    if len(set(codes)) != len(codes) or set(codes) - candidates.keys():
        raise ValueError("Invalid price list candidates")
    for rank, code in enumerate(codes, 1):
        details = candidates[code]
        rent, count = details.get("market_monthly_rent_q2_won"), details.get("sample_count")
        if type(rent) is not int or rent < 0 or type(count) is not int or count < 1:
            raise ValueError("Missing price list evidence")
        details["api_low_cost"] = {"rank": rank, "monthly_rent_q2_won": rent, "sample_count": count,
                                   "policy_version": policy}


def process_next(db: Session, http: httpx.Client, endpoint: str, token: str, worker_id: str,
                 spatial_provider=None) -> bool:
    with db.begin():
        ensure_service_role(db, "eh_r3_worker")
        db.execute(text("SELECT ops.api_worker_pulse('recommendation')"))
        db.execute(text("SELECT ops.reap()"))
        claim = db.execute(text("SELECT job_id,claim_id FROM ops.claim(:worker)"),
                           {"worker": worker_id}).one_or_none()
        if claim is None:
            return False
        params = {"job": claim.job_id, "claim": claim.claim_id}
        work = db.scalar(text("SELECT ops.work_input(:job,:claim)"), params)
    if work is None:
        return True
    if work.get("workflow_current") is False:
        _fail(db, params, "STALE_CONTEXT")
        return True
    try:
        payload = _evaluation_input(work)
        if spatial_provider is not None and "recommendation_workflow" in work:
            payload["spatial_evidence"] = spatial_provider.recommendation_evidence(work)
        response = http.post(endpoint, json=payload, follow_redirects=False,
                             headers={"Authorization": f"Bearer {token}"})
        response.raise_for_status()
        result = Evaluation.model_validate(response.json())
        rows = _ranked_rows(result.rows, work["revision"], work["run"]["api_created"])
        _attach_low_cost_list(rows, result.low_cost_list, work)
        _publish(db, params, rows, result, check_workflow="recommendation_workflow" in work)
    except httpx.TimeoutException:
        _fail(db, params, "TIMEOUT")
    except httpx.HTTPStatusError as exc:
        status = exc.response.status_code
        _fail(db, params, "RATE_LIMITED" if status == 429 else "TRANSIENT" if status >= 500 else "INVALID_RESPONSE")
    except httpx.RequestError:
        _fail(db, params, "TRANSIENT")
    except ApiError as exc:
        _fail(db, params, "TIMEOUT" if exc.status == 504 else "INVALID_RESPONSE" if exc.status == 502 else "TRANSIENT")
    except (ValidationError, ValueError, KeyError, TypeError):
        _fail(db, params, "INVALID_RESPONSE")
    except DBAPIError as exc:
        if getattr(exc.orig, "sqlstate", None) not in {"23514", "23503", "23502", "23505", "22P02", "P0001"}:
            raise
        logger.warning("V08 recommendation publication rejected")
        _fail(db, params, "INVALID_RESPONSE")
    return True


def _publish(db: Session, params: dict[str, UUID], rows: list[dict], result: Evaluation, *, check_workflow: bool) -> None:
    with db.begin():
        if check_workflow:
            current = db.scalar(text("SELECT ops.api_recommendation_workflow_current(:job,:claim)"), params)
            if not current:
                db.execute(text("SELECT ops.fail(:job,:claim,'STALE_CONTEXT')"), params)
                return
        db.execute(text("SELECT reco.publish(:job,:claim,CAST(:rows AS jsonb),:partial,:warning,:reason)"),
                   params | {"rows": dumps(rows, allow_nan=False), "partial": result.partial,
                             "warning": result.warning_code, "reason": result.missing_reason})


def _fail(db: Session, params: dict[str, UUID], code: str) -> None:
    with db.begin():
        db.execute(text("SELECT ops.fail(:job,:claim,:code)"), params | {"code": code})
