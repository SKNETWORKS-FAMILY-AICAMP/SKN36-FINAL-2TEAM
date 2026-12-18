"""이슈 #27 및 전처리 v1.2 기준 서울 전월세 실거래 원장 생성."""

import argparse
import csv
import hashlib
import json
import re
import sys
from collections import Counter, defaultdict
from contextlib import closing
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory

from data.integration.enrich_rent import CITY, EXTRA, NAME, SOURCE_FIELDS, YEAR, csv_rows, normalized


STORAGE = Path(__file__).resolve().parents[1] / "storage"
DEFAULT_INPUT = STORAGE / "interim"
DEFAULT_RAW = STORAGE / "raw" / "전월세_실거래가"
DATASET = "molit_seoul_rent"
DEFAULT_OUTPUT = STORAGE / "interim" / "price"
VERSION = "1.2.0"
MONTHS = ("202511", "202512", *(f"2026{month:02d}" for month in range(1, 11)))
INPUT_NAME = "서울특별시_전월세_실거래가_{}_보강.csv"
RAW_NAME = "수도권_전월세_실거래가_{}.csv"
INPUT_PATTERN = re.compile(INPUT_NAME.format(r"([0-9]{6})").replace(".csv", r"\.csv"))
DISTRICT = re.compile(r"[0-9]{5}")
NUMBER = re.compile(r"-?(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)(?:\.[0-9]+)?")
INTEGER = re.compile(r"-?[0-9]+")
MAX_INT = 2**63 - 1
HOUSING = {
    "아파트": ("APARTMENT", "RTMSDataSvcAptRent", "aptNm"),
    "연립·다세대": ("MULTI_FAMILY", "RTMSDataSvcRHRent", "mhouseNm"),
    "단독·다가구": ("DETACHED", "RTMSDataSvcSHRent", None),
    "오피스텔": ("OFFICETEL", "RTMSDataSvcOffiRent", "offiNm"),
}
CONTRACT_TYPES = {"신규": "NEW", "갱신": "RENEWAL"}
RENEWAL_VALUES = {"사용": True, "미사용": False, "Y": True, "N": False, "O": True, "X": False}
AMOUNTS = {
    "deposit_won": "deposit", "monthly_rent_won": "monthlyRent",
    "previous_deposit_won": "preDeposit", "previous_monthly_rent_won": "preMonthlyRent",
}
AREAS = {"exclusive_area": "excluUseAr", "gross_floor_area": "totalFloorAr"}
METRICS = ("deposit_won", "monthly_rent_won", *AREAS)
STATUS_FIELDS = (
    "source_record_id", "legal_dong_code", "admin_dong_id", "approval_year", "build_year",
    "contract_type", "renewal_right_used", "rent_type", "floor", "building_name", "jibun",
    "cancellation_status", "cancellation_date", *AMOUNTS, *AREAS,
)
REVIEW_STATUSES = {"UNKNOWN", "UNVERIFIED", "INVALID_VALUE", "PARSE_FAILED", "CONFLICT"}
REVIEW_IF_MISSING = ("build_year", "building_name", "contract_type", "floor", "jibun")
# 원천 JSON은 원본 위치로 추적한다. 아래 공개 필드만 꺼내 정제 결과에 반영한다.
CANCEL_KEYS = ("cdealType", "cdealDay")
ADDRESS_FIELDS = {
    "apartment_source_id": "aptSeq", "road_name": "roadnm", "road_locality_code": "roadnmbcd",
    "road_main_number": "roadnmbonbun", "road_sub_number": "roadnmbubun", "road_name_code": "roadnmcd",
    "road_name_sequence": "roadnmseq", "road_sigungu_code": "roadnmsggcd",
}
SENSITIVE = re.compile(r"(?i)-----BEGIN [A-Z ]*PRIVATE KEY-----|(?:api[_-]?key|servicekey|access[_-]?token|password)\s*[=:]\s*[^\s&]{8,}")


def parquet_schema(pa):
    groups = (
        (pa.string(), (
            "record_id", "source_dataset_id", "source_file_name", "source_record_id", "source_locator",
            "source_version", "preprocessing_version", "quality_status", "source_endpoint", "source_row_hash",
            "contract_month", "housing_type", "housing_type_raw", "housing_subtype_raw", "sido_code", "sigungu_code",
            "sigungu_name", "legal_dong_name", "legal_dong_code", "admin_dong_id", "region_code_raw",
            "region_code_system", "region_code_version", "region_status", "jibun", "building_name", "address",
            "address_type", "area_type", "contract_type", "contract_type_raw", "contract_period_raw", "rent_type",
            "cancellation_status", "cancellation_status_raw", "cancellation_date_raw", "enrichment_file_name",
            "enrichment_version", "sigungu_name_enriched", "building_name_nav_reference", "approval_year_source",
            *ADDRESS_FIELDS,
        )),
        (pa.int64(), ("source_row_number", "occurrence_no", "enrichment_row_number", *AMOUNTS)),
        (pa.int32(), ("floor", "build_year", "approval_year")),
        (pa.date32(), ("contract_date", "cancellation_date")),
        (pa.bool_(), ("renewal_right_used",)),
        (pa.decimal128(18, 4), tuple(AREAS)),
        (pa.list_(pa.string()), ("quality_flags",)),
    )
    required = {
        "record_id", "source_dataset_id", "source_file_name", "source_locator", "source_version",
        "preprocessing_version", "quality_status", "source_endpoint", "source_row_hash", "contract_month",
        "housing_type", "housing_type_raw", "sido_code", "sigungu_code", "region_code_raw", "region_status",
        "region_code_system", "region_code_version", "source_row_number", "occurrence_no", "enrichment_row_number",
        "enrichment_file_name", "enrichment_version", "deposit_won", "monthly_rent_won", "contract_date",
        "contract_type", "quality_flags",
    }
    return pa.schema([
        *(pa.field(name, kind, nullable=name not in required) for kind, fields in groups for name in fields),
        *(pa.field(f"{name}_status", pa.string(), nullable=False) for name in STATUS_FIELDS),
    ])


def json_text(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def digest(value):
    return hashlib.sha256(json_text(value).encode("utf-8")).hexdigest()


def file_digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def input_pairs(input_path, raw_dir):
    if input_path.is_dir():
        paths = [(month, input_path / INPUT_NAME.format(month)) for month in MONTHS]
    else:
        match = INPUT_PATTERN.fullmatch(input_path.name)
        if not match or match[1] not in MONTHS:
            raise ValueError("입력은 보강 CSV 폴더 또는 202511~202610의 서울 월별 보강 CSV여야 합니다.")
        paths = [(match[1], input_path)]
    pairs = [(month, overlay, raw_dir / RAW_NAME.format(month)) for month, overlay in paths]
    missing = [str(path) for _, overlay, raw in pairs for path in (overlay, raw) if not path.is_file()]
    if missing:
        raise ValueError("필수 월별 파일 누락\n" + "\n".join(missing))
    return pairs


def parse_object(value, column):
    if not value.strip():
        return {}
    data = json.loads(value)
    if not isinstance(data, dict):
        raise ValueError(f"{column}은 JSON 객체여야 합니다.")
    return data


def money_won(value):
    if len(value) > 28 or not NUMBER.fullmatch(value):
        raise ValueError("invalid money")
    won = Decimal(value.replace(",", "")).scaleb(4)
    if not 0 <= won <= MAX_INT or won != won.to_integral_value():
        raise ValueError("money is not an exact nonnegative Int64 won amount")
    return int(won)


def area_decimal(value):
    if len(value) > 30 or not NUMBER.fullmatch(value):
        raise ValueError("invalid area")
    area = Decimal(value.replace(",", ""))
    if not 0 < area < 10**14 or area != area.quantize(Decimal("0.0001")):
        raise ValueError("area exceeds decimal128(18,4) or is not positive")
    return area.quantize(Decimal("0.0001"))


def floor_number(value):
    if len(value) > 11 or not INTEGER.fullmatch(value) or not -(2**31) <= int(value) < 2**31:
        raise ValueError("invalid floor")
    return int(value)


def year_number(value):
    if not re.fullmatch(r"[0-9]{4}", value) or int(value) < 1:
        raise ValueError("invalid year")
    return int(value)


def set_optional(row, name, raw_value, converter, *, missing="NOT_PROVIDED"):
    value = normalized(raw_value)
    if not value:
        row[f"{name}_status"] = missing
        return
    try:
        row[name] = converter(value)
    except (ValueError, KeyError, ArithmeticError):
        row[f"{name}_status"] = "INVALID_VALUE"
        row["quality_flags"].append(f"{name}_invalid_value")
    else:
        row[f"{name}_status"] = "VALID"


def cancellation(row, extra):
    raw_type, raw_date = (extra.get(key) for key in CANCEL_KEYS)
    kind = normalized(raw_type).upper() if isinstance(raw_type, str) else ""
    day = normalized(raw_date) if isinstance(raw_date, str) else ""
    row.update(cancellation_status_raw=kind or None, cancellation_date_raw=day or None)
    if day:
        try:
            parsed = date.fromisoformat(day)
            if not re.fullmatch(r"[0-9]{8}|[0-9]{4}-[0-9]{2}-[0-9]{2}", day) or parsed < row["contract_date"]:
                raise ValueError
            if kind in {"N", "미취소", "정상"}:
                row["cancellation_status_status"] = row["cancellation_date_status"] = "CONFLICT"
                row["quality_flags"].append("cancellation_conflict")
                return
            row["cancellation_date"] = parsed
            row["cancellation_date_status"] = "VALID"
        except ValueError:
            row["cancellation_date_status"] = "INVALID_VALUE"
            row["quality_flags"].append("cancellation_date_invalid_value")
    elif raw_date is not None and not isinstance(raw_date, str):
        row["cancellation_date_status"] = "INVALID_VALUE"
        row["quality_flags"].append("cancellation_date_invalid_value")
    if row.get("cancellation_date") or kind in {"Y", "취소", "해제"}:
        row["cancellation_status"] = "CANCELLED"
    elif kind in {"N", "미취소", "정상"}:
        row["cancellation_status"] = "NOT_CANCELLED"
    elif kind or (raw_type is not None and not isinstance(raw_type, str)):
        row["cancellation_status_status"] = "UNKNOWN"
        row["quality_flags"].append("cancellation_status_unknown")
    if row.get("cancellation_status"):
        row["cancellation_status_status"] = "VALID"


def enrichment(row, overlay):
    try:
        audit = parse_object(overlay["보강_판정_JSON"], "보강_판정_JSON")
    except ValueError:
        row["quality_flags"].append("enrichment_audit_invalid")
        return
    for key, field, value in (
        ("sggNm", "sigungu_name_enriched", overlay[CITY]),
        ("offiNm", "building_name_nav_reference", overlay[NAME]),
        ("buildYear", "approval_year", overlay[YEAR]),
    ):
        candidate = normalized(value)
        if not candidate:
            continue
        proof = audit.get(key)
        if not isinstance(proof, dict) or proof.get("판정") != "보완":
            row["quality_flags"].append(f"{field}_unverified")
            if field == "approval_year":
                row["approval_year_status"] = "UNVERIFIED"
            continue
        if field == "approval_year":
            if not re.fullmatch(r"[0-9]{4}", candidate) or not 1900 <= int(candidate) <= row["contract_date"].year:
                row["quality_flags"].append("approval_year_invalid_value")
                row["approval_year_status"] = "INVALID_VALUE"
                continue
            row[field] = int(candidate)
            row["approval_year_source"] = "building_register_enrichment"
            row["approval_year_status"] = "VALID"
        else:
            row[field] = candidate


def standardized(raw, overlay, month, district):
    source = {key: normalized(value) for key, value in raw.items()}
    if source["계약년월"] != month:
        raise ValueError("source_month_mismatch")
    housing = HOUSING.get(source["주택유형"])
    if not housing:
        raise ValueError("housing_type_invalid")
    housing_type, endpoint, name_key = housing
    try:
        year, mo, day = (source[field] for field in ("dealYear", "dealMonth", "dealDay"))
        if not (re.fullmatch(r"[0-9]{4}", year) and all(re.fullmatch(r"[0-9]{1,2}", s) for s in (mo, day))):
            raise ValueError
        contracted = date(int(year), int(mo), int(day))
    except ValueError as error:
        raise ValueError("contract_date_invalid") from error
    if contracted.strftime("%Y%m") != month:
        raise ValueError("contract_date_month_mismatch")

    row = {f"{field}_status": "NOT_PROVIDED" for field in STATUS_FIELDS}
    row.update(
        source_endpoint=endpoint, contract_month=f"{month[:4]}-{month[4:]}", contract_date=contracted,
        housing_type=housing_type, housing_type_raw=source["주택유형"], housing_subtype_raw=source["houseType"] or None,
        sido_code="11", sigungu_code=district, sigungu_name=source["sggNm"] or None,
        legal_dong_name=source["umdNm"] or None, region_code_raw=raw["LAWD_CD"],
        region_code_system="molit_lawd_sigungu", region_code_version="UNVERIFIED", region_status="IN_SCOPE",
        contract_type=CONTRACT_TYPES.get(source["contractType"], "UNKNOWN"),
        contract_type_raw=source["contractType"] or None, contract_period_raw=raw["contractTerm"] or None,
        quality_flags=[],
    )
    statuses = row["quality_flags"]
    row["contract_type_status"] = (
        "VALID" if row["contract_type"] != "UNKNOWN" else "UNKNOWN" if source["contractType"] else "NOT_PROVIDED"
    )
    for field, key in AMOUNTS.items():
        set_optional(row, field, source[key], money_won)
    for field in ("deposit_won", "monthly_rent_won"):
        if field not in row:
            raise ValueError(f"{field}_{row[f'{field}_status'].lower()}")
    if row["monthly_rent_won"] > 0:
        row["rent_type"] = "MONTHLY_RENT"
    elif row["deposit_won"] > 0:
        row["rent_type"] = "JEONSE"
    else:
        row["rent_type_status"] = "UNKNOWN"
        statuses.append("both_amounts_zero")
    if row.get("rent_type"):
        row["rent_type_status"] = "VALID"

    for field, key in AREAS.items():
        set_optional(row, field, source[key], area_decimal)
    row["area_type"] = "EXCLUSIVE" if "exclusive_area" in row else "GROSS_FLOOR" if "gross_floor_area" in row else None
    set_optional(row, "build_year", source["buildYear"], year_number)
    if row.get("build_year", 0) > contracted.year:
        statuses.append("build_year_after_contract_year")
    set_optional(row, "floor", source["floor"], floor_number)
    set_optional(row, "renewal_right_used", source["useRRRight"].upper(), RENEWAL_VALUES.__getitem__)
    name = source[name_key] if name_key else ""
    set_optional(row, "building_name", "" if name_key == "mhouseNm" and name == "-" else name,
                 str, missing="NOT_APPLICABLE" if name_key is None else "NOT_PROVIDED")
    set_optional(row, "jibun", source["jibun"], str,
                 missing="NOT_DISCLOSED" if housing_type == "DETACHED" else "NOT_PROVIDED")
    try:
        extra = parse_object(raw["기타필드_JSON"], "기타필드_JSON")
    except ValueError:
        extra = {}
        statuses.append("source_extra_json_invalid")
        row["cancellation_status_status"] = row["cancellation_date_status"] = "PARSE_FAILED"
    cancellation(row, extra)
    for field, key in ADDRESS_FIELDS.items():
        value = extra.get(key)
        if isinstance(value, str):
            row[field] = normalized(value) or None
        elif value is not None:
            statuses.append(f"{field}_invalid_value")
    road, main, sub = (row.get(key) for key in ("road_name", "road_main_number", "road_sub_number"))
    if road and main and re.fullmatch(r"[0-9]{1,5}", main) and int(main):
        if not sub or re.fullmatch(r"[0-9]{1,5}", sub):
            number = f"{main}-{sub}" if sub and int(sub) else main
            row.update(address=f"{road} {number}", address_type="ROAD")
        else:
            statuses.append("road_sub_number_invalid_value")
    enrichment(row, overlay)
    if any(isinstance(value, str) and SENSITIVE.search(value) for value in row.values()):
        raise ValueError("possible_credential_in_output")
    return row


def issue_row(raw_file, line, disposition, reason):
    return {
        "source_file_name": raw_file.name, "source_row_number": line,
        "source_locator": f"csv:record={line}", "disposition": disposition,
        "quality_status": "FAIL", "reason": reason,
    }


def iter_overlay(path):
    previous = 0
    for number, row in csv_rows(path, (*SOURCE_FIELDS, *EXTRA), exact=True):
        marker = row["원본_행"]
        if not re.fullmatch(r"[1-9][0-9]{0,17}", marker) or int(marker) <= previous:
            raise ValueError(f"{path.name} {number:,}행의 전국 원본 행 번호가 유효하지 않거나 중복됐습니다.")
        previous = int(marker)
        yield previous, number, row


def month_rows(month, overlay, raw, versions, rejected):
    dispositions = Counter()
    occurrences = Counter()
    accepted = []
    with closing(iter_overlay(overlay)) as enriched, closing(csv_rows(raw, SOURCE_FIELDS, exact=True)) as originals:
        current = next(enriched, None)
        for raw_line, source in originals:
            district = source["LAWD_CD"].strip()
            valid_district = DISTRICT.fullmatch(district) and district == source["sggCd"].strip()
            if current and current[0] < raw_line:
                raise ValueError(f"{overlay.name}에 대사할 수 없는 원본 행 {current[0]:,}이 있습니다.")
            matching = current is not None and current[0] == raw_line
            if matching:
                _, overlay_line, values = current
                if any(source[k] != values[k] for k in SOURCE_FIELDS):
                    raise ValueError(f"{overlay.name} 원본 행 {raw_line:,}의 보강 전 값이 전국 원본과 다릅니다.")
                current = next(enriched, None)
                dispositions["overlay_matched"] += 1
            dispositions["input"] += 1
            if not valid_district:
                dispositions["scope_unverified"] += 1
            if valid_district and not district.startswith("11"):
                if matching:
                    raise ValueError(f"{overlay.name} 원본 {raw_line:,}행에 서울 외 거래가 포함됐습니다.")
                dispositions["OUT_OF_SCOPE"] += 1
                continue
            if valid_district and not matching:
                raise ValueError(f"{overlay.name}에 전국 원본 서울 거래 {raw_line:,}행이 없습니다.")
            try:
                if not valid_district:
                    raise ValueError("sigungu_invalid_or_conflict")
                row = standardized(source, values, month, district)
            except ValueError as error:
                dispositions["REJECTED"] += 1
                rejected.write(json_text(issue_row(raw, raw_line, "REJECTED", str(error))) + "\n")
                continue
            # 보강값을 배제하고 원본 관측 범위와 원본 행 내용으로 ID를 만든다.
            original_hash = digest([normalized(source[key]) for key in SOURCE_FIELDS])
            identity = row["source_endpoint"], month, district, original_hash
            occurrences[identity] += 1
            row.update(
                record_id=digest([*identity, occurrences[identity]]), source_row_hash=original_hash,
                occurrence_no=occurrences[identity], source_dataset_id=DATASET, source_record_id=None,
                source_file_name=raw.name, source_row_number=raw_line, source_locator=f"csv:record={raw_line}",
                source_version=versions["raw"], preprocessing_version=VERSION, enrichment_file_name=overlay.name,
                enrichment_row_number=overlay_line, enrichment_version=versions["overlay"],
            )
            accepted.append(row)
            dispositions["ACCEPTED"] += 1
        if current is not None:
            raise ValueError(f"{overlay.name}의 원본 행 번호가 원본 파일 범위를 초과합니다.")
    if not dispositions["input"] or not accepted:
        raise ValueError(f"{month}에 저장 가능한 서울 거래가 없습니다.")
    return accepted, dispositions


def extreme_flags(rows):
    groups = defaultdict(list)
    for row in rows:
        groups[row["housing_type"], row.get("rent_type")].append(row)
    for group in groups.values():
        for field in METRICS:
            values = sorted(row[field] for row in group if row.get(field, 0) > 0)
            if len(values) < 20:
                continue
            q1, q3 = values[(len(values)-1)//4], values[(len(values)-1)*3//4]
            if q1 == q3:
                continue
            lower, upper = q1 - 3 * (q3 - q1), q3 + 3 * (q3 - q1)
            for row in group:
                value = row.get(field)
                if value is not None and value > 0 and not lower <= value <= upper:
                    row["quality_flags"].append(f"{field}_extreme")


def month_report(month, rows, counts):
    statuses = Counter()
    flags = Counter()
    for row in rows:
        flags.update(row["quality_flags"])
        warn = (
            bool(row["quality_flags"])
            or any(row[f"{field}_status"] in REVIEW_STATUSES for field in STATUS_FIELDS)
            or any(row[f"{field}_status"] == "NOT_PROVIDED" for field in REVIEW_IF_MISSING)
        )
        row["quality_status"] = "WARNING" if warn else "PASS"
        statuses[row["quality_status"]] += 1
    # 수집 단위 중복 증빙이 없는 동일 내용 거래는 모두 유지한다.
    counts["DUPLICATE"] = 0
    accounted = sum(counts[key] for key in ("ACCEPTED", "REJECTED", "DUPLICATE", "OUT_OF_SCOPE"))
    if accounted != counts["input"] or len(rows) != len({row["record_id"] for row in rows}):
        raise ValueError(f"{month} 건수 대사 또는 레코드 ID 검증 실패")
    def ratio(numerator, denominator):
        return {"numerator": numerator, "denominator": denominator,
                "percent": round(100 * numerator / denominator, 6) if denominator else None}
    in_scope = counts["input"] - counts["OUT_OF_SCOPE"] - counts["scope_unverified"]
    return {
        "reference_period": f"{month[:4]}-{month[4:]}",
        "input": counts["input"], "overlay_rows_matched": counts["overlay_matched"],
        "accepted": counts["ACCEPTED"], "duplicate_excluded": 0, "rejected": counts["REJECTED"],
        "out_of_scope": counts["OUT_OF_SCOPE"], "reconciliation_difference": counts["input"] - accounted,
        "region_scope_unverified": counts["scope_unverified"],
        "identical_observations_preserved": sum(row["occurrence_no"] > 1 for row in rows),
        "quality_status": dict(statuses), "quality_flags": dict(flags),
        "housing_type": dict(Counter(row["housing_type"] for row in rows)),
        "retention": ratio(len(rows), counts["input"]), "in_scope_retention": ratio(len(rows), in_scope),
        "usable_rate": ratio(len(rows), in_scope),
        "quarantine_rate": ratio(counts["REJECTED"], counts["input"]),
        "out_of_scope_rate": ratio(counts["OUT_OF_SCOPE"], counts["input"]),
        "outlier_rates": {
            field: ratio(flags[f"{field}_extreme"], sum(row.get(field, 0) > 0 for row in rows)) for field in METRICS
        },
        "field_quality": {
            field: {
                "status_counts": dict(Counter(row[f"{field}_status"] for row in rows)),
                "missing_rate": ratio(
                    sum(row.get(field) is None and row[f"{field}_status"] != "NOT_APPLICABLE" for row in rows),
                    sum(row[f"{field}_status"] != "NOT_APPLICABLE" for row in rows),
                ),
            } for field in STATUS_FIELDS
        },
        "api_collection_completeness": "UNVERIFIED",
    }


def schema_report(schema):
    mapping = {
        **{key: {"source": value, "unit": "KRW", "conversion": "만원 × 10000"} for key, value in AMOUNTS.items()},
        **{key: {"source": value, "unit": "m²", "conversion": "exact decimal128(18,4)"} for key, value in AREAS.items()},
        **{key: {"source": f"기타필드_JSON.{value}"} for key, value in ADDRESS_FIELDS.items()},
        "contract_date": {"source": ["dealYear", "dealMonth", "dealDay"]},
        "contract_month": {"source": "계약년월"}, "sigungu_code": {"source": "LAWD_CD + sggCd"},
        "legal_dong_name": {"source": "umdNm"}, "source_row_number": {"source": "원본_행", "unit": "1-based CSV record"},
        "record_id": {"source": ["source_endpoint", "contract_month", "sigungu_code", "source_row_hash", "occurrence_no"]},
        "housing_type": {"source": "주택유형", "allowed_values": [item[0] for item in HOUSING.values()]},
        "contract_type": {"source": "contractType", "allowed_values": [*CONTRACT_TYPES.values(), "UNKNOWN"]},
        "rent_type": {"source": ["deposit_won", "monthly_rent_won"], "allowed_values": ["JEONSE", "MONTHLY_RENT"]},
        "approval_year": {"source": YEAR, "rule": "보강 판정이 확인된 대장 사용승인연도"},
        "build_year": {"source": "buildYear", "unit": "year"}, "floor": {"source": "floor", "unit": "floor"},
        "renewal_right_used": {"source": "useRRRight"}, "contract_period_raw": {"source": "contractTerm"},
        "cancellation_status": {"source": CANCEL_KEYS}, "cancellation_date": {"source": "cdealDay"},
        "source_dataset_id": {"rule": "이 결과에 지정한 데이터셋 ID"},
        "source_record_id": {"rule": "공개 원본에 공식 개별 계약 ID가 없어 NULL"},
        "source_file_name": {"rule": "행 번호로 대조한 수도권 원본 CSV 파일명"},
        "source_locator": {"rule": "헤더를 제외한 1-based CSV 논리 행 위치"},
        "source_version": {"rule": "해당 수도권 원본 파일의 SHA-256"},
        "preprocessing_version": {"rule": "전처리 규칙 버전"},
        "source_endpoint": {"source": "주택유형", "rule": "수집 코드의 유형별 국토교통부 API 이름"},
        "source_row_hash": {"rule": "NFC·공백 정리한 26개 원본 열을 원래 컬럼 순서로 해시"},
        "occurrence_no": {"rule": "동일 endpoint·계약월·시군구·행 해시 내 원본 순서의 관측 순번"},
        "housing_type_raw": {"source": "주택유형"}, "housing_subtype_raw": {"source": "houseType"},
        "sido_code": {"source": "LAWD_CD", "allowed_values": ["11"]},
        "sigungu_name": {"source": "sggNm"}, "jibun": {"source": "jibun"},
        "legal_dong_code": {"rule": "원본에 10자리 코드가 없어 NULL. 명칭으로 신규 배정하지 않음"},
        "admin_dong_id": {"rule": "원본 미제공. 신규 배정하지 않음"},
        "region_code_raw": {"source": "LAWD_CD"},
        "region_code_system": {"allowed_values": ["molit_lawd_sigungu"]},
        "region_code_version": {"rule": "원천 행정구역코드의 적용 판본 미제공"},
        "region_status": {"rule": "일치하는 두 시군구 코드의 서울 접두부로 확인", "allowed_values": ["IN_SCOPE"]},
        "building_name": {"source": ["aptNm", "mhouseNm", "offiNm"]},
        "address": {"source": ["road_name", "road_main_number", "road_sub_number"], "rule": "유효 원천 구성값 결합"},
        "address_type": {"allowed_values": ["ROAD"]}, "area_type": {"allowed_values": ["EXCLUSIVE", "GROSS_FLOOR"]},
        "contract_type_raw": {"source": "contractType"},
        "cancellation_status_raw": {"source": "기타필드_JSON.cdealType"},
        "cancellation_date_raw": {"source": "기타필드_JSON.cdealDay"},
        "enrichment_file_name": {"rule": "보강 전 원문을 대조한 서울 보강 CSV 파일명"},
        "enrichment_row_number": {"rule": "서울 보강 CSV의 1-based 논리 행 번호"},
        "enrichment_version": {"rule": "서울 보강 CSV 파일의 SHA-256"},
        "sigungu_name_enriched": {"source": CITY}, "building_name_nav_reference": {"source": NAME},
        "approval_year_source": {"rule": "보강 판정이 확인된 경우의 출처"},
        "quality_status": {"allowed_values": ["PASS", "WARNING"], "rule": "실패 행은 격리 산출물에 기록"},
        "quality_flags": {"rule": "선택 필드 오류·원천 충돌·이상치·검토 필요 사유"},
        **{f"{field}_status": {"rule": f"{field}의 원천 제공, 값 검증 또는 결측 상태"} for field in STATUS_FIELDS},
    }
    return {
        "dataset": DATASET, "version": VERSION, "null_representation": "Parquet NULL",
        "columns": [dict(name=field.name, type=str(field.type), nullable=field.nullable, **mapping.get(field.name, {}))
                    for field in schema],
        "outliers": "월·주택유형·전월세 유형별 양수 20건 이상 및 IQR > 0일 때 외곽 경계(3×IQR)로 경고",
        "original_values": "전국 원본 파일명·SHA-256 및 논리 행 번호로 대조",
        "regional_scope": "서울 시군구코드로 범위 확인. 신규 법정동·행정동 코드를 배정하지 않음",
    }


def write_json(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def run(pairs, output, pa, pq):
    inputs = {month: {"overlay": file_digest(overlay), "raw": file_digest(raw)} for month, overlay, raw in pairs}
    metadata = {
        "dataset": DATASET, "preprocessing_version": VERSION, "rule_document": "escape_home_preprocessing_final_v1.2.md",
        "implementation_sha256": file_digest(Path(__file__)), "python_version": sys.version.split()[0],
        "pyarrow_version": pa.__version__, "inputs": inputs,
        "source_provider": "국토교통부", "source_files": {
            month: {"raw": raw.name, "overlay": overlay.name} for month, overlay, raw in pairs
        },
    }
    run_id = digest(metadata)
    destination = output / run_id
    if destination.exists():
        if all((destination / name).is_file() for name in (f"{DATASET}_cleaned.parquet", "manifest.json", "schema.json",
                                                          "validation_report.json", "rejected/rejected_records.jsonl")):
            previous = json.loads((destination / "manifest.json").read_text(encoding="utf-8"))
            if previous.get("run_id") == run_id:
                return destination
        raise ValueError(f"동일 실행 경로의 기존 결과를 확인할 수 없습니다: {destination}")
    output.mkdir(parents=True, exist_ok=True)
    arrow_schema = parquet_schema(pa)
    parquet_name = f"{DATASET}_cleaned.parquet"
    reports = []
    with TemporaryDirectory(prefix=".seoul-rent-", dir=output) as work:
        staged = Path(work) / run_id
        rejected_dir = staged / "rejected"
        rejected_dir.mkdir(parents=True)
        with (
            pq.ParquetWriter(staged / parquet_name, arrow_schema, compression="zstd") as writer,
            (rejected_dir / "rejected_records.jsonl").open("w", encoding="utf-8", newline="\n") as rejected,
        ):
            for month, overlay, raw in pairs:
                rows, counts = month_rows(month, overlay, raw, inputs[month], rejected)
                extreme_flags(rows)
                report = month_report(month, rows, counts)
                reports.append(report)
                table = pa.Table.from_pylist(rows, schema=arrow_schema)
                table.validate(full=True)
                if any(not field.nullable and table[field.name].null_count for field in arrow_schema):
                    raise ValueError(f"{month} 산출물의 필수값에 NULL이 있습니다.")
                writer.write_table(table)
                if file_digest(overlay) != inputs[month]["overlay"] or file_digest(raw) != inputs[month]["raw"]:
                    raise ValueError(f"처리 중 {month} 입력 파일이 변경됐습니다.")
                print(f"{month} 정상 {report['accepted']:,}행 / 격리 {report['rejected']:,}행", flush=True)
        expected = sum(item["accepted"] for item in reports)
        if pq.ParquetFile(staged / parquet_name).metadata.num_rows != expected:
            raise ValueError("저장된 Parquet 행 수가 검증 건수와 다릅니다.")
        with (rejected_dir / "rejected_records.jsonl").open(encoding="utf-8") as stream:
            if sum(1 for _ in stream) != sum(item["rejected"] for item in reports):
                raise ValueError("저장된 격리 행 수가 검증 건수와 다릅니다.")
        write_json(staged / "manifest.json", {**metadata, "run_id": run_id, "records": expected,
                                               "processed_at": datetime.now(timezone.utc).isoformat()})
        write_json(staged / "schema.json", schema_report(arrow_schema))
        write_json(staged / "validation_report.json", {"run_id": run_id, "months": reports})
        staged.rename(destination)
    return destination


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, default=DEFAULT_INPUT, help="서울 보강 CSV 폴더 또는 월별 CSV 하나")
    parser.add_argument("--raw-dir", type=Path, default=DEFAULT_RAW, help="수도권 월별 원본 CSV 폴더")
    parser.add_argument("--output", type=Path, default=DEFAULT_OUTPUT, help="전처리 실행 결과 저장 폴더")
    args = parser.parse_args()
    try:
        import pyarrow as pa
        import pyarrow.parquet as pq
    except ModuleNotFoundError:
        parser.exit(1, "Parquet 처리에 pyarrow가 필요합니다. python -m pip install -r requirements.txt\n")
    try:
        destination = run(input_pairs(args.input, args.raw_dir), args.output, pa, pq)
    except (OSError, ValueError, csv.Error, pa.ArrowException) as error:
        parser.exit(1, f"서울 전월세 전처리 실패: {error}\n")
    print(f"전처리 완료: {destination}")


if __name__ == "__main__":
    main()
