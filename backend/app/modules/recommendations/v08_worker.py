from json import dumps
from logging import getLogger
from uuid import UUID

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from ...db.v08 import ensure_service_role


logger = getLogger(__name__)


class Evaluation(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    rows: list[dict] = Field(min_length=1)
    partial: bool = False
    warning_code: str | None = None
    missing_reason: str | None = None


def _ranked_rows(rows: list[dict], revision: dict, api_created: bool) -> list[dict]:
    result = [row | {"lists": []} for row in rows]
    ranked = sorted((row for row in result if row["evaluation_status"] == "RANKED"),
                    key=lambda row: (row["total_rank"], row["dong"]))
    district_dongs = revision.get("selected_dong_codes")
    dongs = set(district_dongs if district_dongs is not None else revision.get("preferred_dongs") or [])
    districts = set(revision.get("selected_gu_codes") or [])
    selected = [row for row in ranked if row["dong"] in dongs or row["dong"][:5] in districts]
    for row in ranked:
        details = row["details"]
        counts = details["housing_type_counts"]
        samples = [details["area_excluded_count"], *(point["trade_count"] for point in row["points"])]
        if not isinstance(counts, dict) or any(type(value) is not int or value < 0 for value in [
            *samples, *counts.values(),
        ]):
            raise ValueError("Missing or invalid recommendation sample evidence")
    for scope, candidates in (("SEOUL", ranked), ("SELECTED", selected if api_created else [])):
        within = [row for row in candidates if row.get("within_limits") is True]
        for kind, ranked_list in (("DEFAULT", candidates), ("WITHIN_LIMITS", within)):
            for rank, row in enumerate(ranked_list[:3], 1):
                row["lists"].append({"region_scope": scope, "list_type": kind, "list_rank": rank})
    return result


def _evaluation_input(work: dict) -> dict:
    return {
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


def process_next(db: Session, http: httpx.Client, endpoint: str, token: str, worker_id: str) -> bool:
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
    try:
        response = http.post(endpoint, json=_evaluation_input(work), follow_redirects=False,
                             headers={"Authorization": f"Bearer {token}"})
        response.raise_for_status()
        result = Evaluation.model_validate(response.json())
        rows = _ranked_rows(result.rows, work["revision"], work["run"]["api_created"])
        with db.begin():
            db.execute(text("SELECT reco.publish(:job,:claim,CAST(:rows AS jsonb),:partial,:warning,:reason)"),
                       params | {"rows": dumps(rows, allow_nan=False), "partial": result.partial,
                                 "warning": result.warning_code, "reason": result.missing_reason})
    except httpx.TimeoutException:
        _fail(db, params, "TIMEOUT")
    except httpx.HTTPStatusError as exc:
        status = exc.response.status_code
        _fail(db, params, "RATE_LIMITED" if status == 429 else "TRANSIENT" if status >= 500 else "INVALID_RESPONSE")
    except httpx.RequestError:
        _fail(db, params, "TRANSIENT")
    except (ValidationError, ValueError, KeyError, TypeError):
        _fail(db, params, "INVALID_RESPONSE")
    except DBAPIError as exc:
        if getattr(exc.orig, "sqlstate", None) not in {"23514", "23503", "23502", "23505", "22P02", "P0001"}:
            raise
        logger.warning("V08 recommendation publication rejected")
        _fail(db, params, "INVALID_RESPONSE")
    return True


def _fail(db: Session, params: dict[str, UUID], code: str) -> None:
    with db.begin():
        db.execute(text("SELECT ops.fail(:job,:claim,:code)"), params | {"code": code})
