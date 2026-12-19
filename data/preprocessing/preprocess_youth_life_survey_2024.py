"""청년 삶 실태조사 2024 (MDIS 총괄(제공), 선택 15개 항목) 전처리 (WBS-047, Issue #80).

입력: MDIS에서 내려받은 CSV (CP949, 15컬럼). 원본은 수정하지 않는다.
출력: {output-dir}/youth_life_survey_2024/runs/{run_id}/
      youth_life_survey_2024_cleaned.parquet, manifest.json, schema.json, validation_report.json
      + {output-dir}/youth_life_survey_2024/latest_success.json

MDIS 원자료 이용조건 확인 전이므로 --output-dir는 레포 밖의 제한된 로컬 위치만 허용한다.

변환 원칙 (근거: data/configs/youth_life_survey_2024.yaml)
- 금액: 만원 원값(정수)을 보존하고 amount_krw = 만원 × 10000 (정수 원)을 추가한다.
- 0은 '지출 없음'이며 NULL로 바꾸지 않는다. 99를 결측 코드로 취급하지 않는다.
- 세부 7개 항목 합계와 총생활비 일치를 강제하지 않고, 총생활비를 다시 만들지 않는다.
  세부 합계 > 총생활비인 행은 WARNING만 표시한다.
- 완전히 같은 행도 지우지 않는다 (중복 후보로만 표시).
- record_id(추적 ID)는 원본 파일 SHA256 + 행 위치로 만든 값이며, 개인·가구 식별자가 아니다.
- 가중치 2종은 원문 문자열과 float64로 보존한다 (10000 곱셈·반올림 없음).
- 조사 지역 코드는 sido_cd가 아니다 (survey_region_code).
- 1인가구 필터·가중평균 산출·서비스 기본값은 handling 범위로 하지 않는다.

실행 예:
  python -m data.preprocessing.preprocess_youth_life_survey_2024 \
      --input <MDIS CSV 경로> --output-dir <레포 밖 제한 폴더>
"""

import argparse
import csv
import io
import re
import sys
from collections import Counter
from decimal import Decimal
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import yaml

from data.preprocessing.prevention_living_common import (
    REPO_ROOT,
    check_result,
    finalize_run,
    fingerprint,
    make_id,
    reconcile,
    sha256_bytes,
)

VERSION = "1.0.0"
CONFIG_PATH = REPO_ROOT / "data" / "configs" / "youth_life_survey_2024.yaml"
OUTPUT_NAME = "youth_life_survey_2024_cleaned.parquet"
WEIGHT = re.compile(r"^\d+(?:\.\d+)?$")

TRACKING_ID_NOTE = (
    "record_id는 원본 파일 SHA256과 데이터 행 위치로 만든 추적 ID다. "
    "개인·가구 식별자가 아니며, 원본 파일이 바뀌면 값이 바뀐다."
)


def load_config(path=CONFIG_PATH):
    return yaml.safe_load(Path(path).read_text(encoding="utf-8"))


def ensure_restricted_output(output_dir):
    """MDIS 결과는 레포 밖에만 저장한다 (Git 추적·공유 사고 방지)."""
    resolved = Path(output_dir).resolve()
    if resolved == REPO_ROOT or REPO_ROOT in resolved.parents:
        raise ValueError("MDIS 전처리 결과는 레포 밖 제한 위치에만 저장한다 (--output-dir 확인)")
    return resolved


def arrow_schema(config):
    fields = [
        ("record_id", pa.string()),
        ("source_dataset_id", pa.string()),
        ("source_record_id", pa.string()),
        ("source_record_id_status", pa.string()),
        ("source_file_name", pa.string()),
        ("source_row_number", pa.int32()),
        ("source_locator", pa.string()),
        ("source_version", pa.string()),
        ("preprocessing_version", pa.string()),
        ("quality_status", pa.string()),
        ("quality_warnings", pa.list_(pa.string())),
        ("survey_year", pa.int16()),
        ("reference_year", pa.int16()),
        ("expense_period", pa.string()),
        ("expense_scope", pa.string()),
        ("amount_source_unit", pa.string()),
        ("amount_unit_status", pa.string()),
    ]

    for column in config["columns"]:
        name = column["field"]
        if column["kind"] == "code":
            fields += [(name, pa.string()), (name.replace("_code", "_label"), pa.string())]
        elif column["kind"] == "integer":
            fields += [(name, pa.int16())]
        elif column["kind"] == "amount":
            fields += [(f"{name}_raw", pa.string()), (f"{name}_manwon", pa.int32()), (f"{name}_krw", pa.int64())]
        elif column["kind"] == "weight":
            fields += [(f"{name}_raw", pa.string()), (name, pa.float64())]

    fields += [
        ("items_sum_manwon", pa.int32()),
        ("items_exceed_total", pa.bool_()),
        ("duplicate_row_group_id", pa.string()),
        ("duplicate_row_group_size", pa.int32()),
    ]
    return pa.schema(fields)


def label_field(name):
    return name.replace("_code", "_label")


def parse_row(values, config):
    """원문 값 → (파싱 결과, 거부 사유 목록). 거부 사유에는 값 자체를 넣지 않는다."""
    row, errors = {}, []

    for column, raw in zip(config["columns"], values):
        name, kind, value = column["field"], column["kind"], raw.strip()

        if kind == "code":
            codes = config["codes"][column["codes"]]
            if value not in codes:
                errors.append(f"INVALID_CODE:{name}")
            row[name] = value
            row[label_field(name)] = codes.get(value)

        elif kind == "integer":
            if not value.isdigit() or not column["min"] <= int(value) <= column["max"]:
                errors.append(f"INVALID_INTEGER:{name}")
                row[name] = None
            else:
                row[name] = int(value)

        elif kind == "amount":
            row[f"{name}_raw"] = raw
            if not value.isdigit() or len(value.lstrip("0") or "0") > column["max_digits"]:
                errors.append(f"INVALID_AMOUNT:{name}")
                row[f"{name}_manwon"] = row[f"{name}_krw"] = None
            else:
                manwon = int(value)
                row[f"{name}_manwon"] = manwon
                row[f"{name}_krw"] = manwon * int(config["amount_unit"]["multiplier"])

        elif kind == "weight":
            row[f"{name}_raw"] = raw
            if not WEIGHT.fullmatch(value) or Decimal(value) <= 0:
                errors.append(f"INVALID_WEIGHT:{name}")
                row[name] = None
            else:
                row[name] = float(value)

    return row, errors


def weighted_mean(rows, field, weight):
    total_w = sum(r[weight] for r in rows)
    return sum(r[weight] * r[f"{field}_manwon"] for r in rows) / total_w if total_w else None


def reproduce_official(rows, config):
    """보고서 표 값과 가중평균 비교 (검증 근거로만 사용, 서비스 가중치를 정하지 않음)."""
    reference = config["official_reference_tables"]
    tolerance = float(reference["tolerance_manwon"])
    seoul = [r for r in rows if r["survey_region_code"] == "11"]
    report = {}

    for weight in ("household_weight", "person_weight"):
        entries = []
        for item in reference["values"]:
            subset = rows if item["scope"] == "전체" else seoul
            mean = weighted_mean(subset, item["field"], weight)
            entries.append({
                "table": item["table"],
                "scope": item["scope"],
                "field": item["field"],
                "official_manwon": item["value"],
                "weighted_mean_manwon": round(mean, 3) if mean is not None else None,
                "within_tolerance": mean is not None and abs(mean - item["value"]) <= tolerance + 1e-9,
            })
        report[weight] = {
            "matched": sum(e["within_tolerance"] for e in entries),
            "compared": len(entries),
            "entries": entries,
        }

    report["interpretation"] = (
        "표 재현 여부는 검증 근거일 뿐 공식 산출 가중치 확정이 아니다 "
        f"(official_table_weight_status={config['weights']['official_table_weight_status']})"
    )
    return report


def build(data, file_name, config):
    """CSV 바이트 → (정제 행, 거부 행, 검증 결과, 통계)."""
    source_version = sha256_bytes(data)
    dataset_id = config["dataset_id"]
    text = data.decode(config["source_encoding"])
    reader = csv.reader(io.StringIO(text, newline=""))
    header = next(reader)

    expected = [c["header"] for c in config["columns"]]
    if [h.strip() for h in header] != expected:
        raise ValueError("CSV 헤더가 설정(youth_life_survey_2024.yaml)의 15개 항목과 다름")

    survey, unit = config["survey"], config["amount_unit"]
    rows, rejected = [], []
    counts = Counter()
    raw_groups = Counter()
    raw_values = {}

    for number, values in enumerate(reader, 1):
        if not values:
            continue
        counts["input"] += 1
        locator = f"line:{number + 1}"

        if len(values) != config["expected_column_count"]:
            counts["rejected"] += 1
            rejected.append(reject_row(dataset_id, file_name, source_version, number, locator, ["INVALID_COLUMN_COUNT"]))
            continue

        parsed, errors = parse_row(values, config)
        if errors:
            counts["rejected"] += 1
            rejected.append(reject_row(dataset_id, file_name, source_version, number, locator, errors))
            continue

        key = tuple(v.strip() for v in values)
        raw_groups[key] += 1
        raw_values[number] = key

        items_sum = sum(parsed[f"{f}_manwon"] for f in config["item_fields"])
        exceeds = items_sum > parsed[f"{config['total_field']}_manwon"]

        rows.append({
            "record_id": make_id(dataset_id, source_version, number),
            "source_dataset_id": dataset_id,
            "source_record_id": None,
            "source_record_id_status": "NOT_PROVIDED",
            "source_file_name": file_name,
            "source_row_number": number,
            "source_locator": locator,
            "source_version": source_version,
            "preprocessing_version": VERSION,
            "quality_status": None,
            "quality_warnings": ["ITEMS_SUM_EXCEEDS_TOTAL"] if exceeds else [],
            "survey_year": survey["survey_year"],
            "reference_year": survey["reference_year"],
            "expense_period": survey["expense_period"],
            "expense_scope": survey["expense_scope"],
            "amount_source_unit": unit["source_unit"],
            "amount_unit_status": unit["amount_unit_status"],
            **parsed,
            "items_sum_manwon": items_sum,
            "items_exceed_total": exceeds,
        })
        counts["accepted"] += 1

    for row in rows:
        size = raw_groups[raw_values[row["source_row_number"]]]
        if size > 1:
            row["duplicate_row_group_id"] = make_id(dataset_id, source_version, "duplicate", *raw_values[row["source_row_number"]])
            row["duplicate_row_group_size"] = size
            row["quality_warnings"] = sorted(row["quality_warnings"] + ["DUPLICATE_ROW_CANDIDATE"])
        else:
            row["duplicate_row_group_id"] = None
            row["duplicate_row_group_size"] = 1
        row["quality_status"] = "WARNING" if row["quality_warnings"] else "PASS"

    weights_lossy = sum(
        Decimal(r[f"{w}_raw"].strip()) != Decimal(repr(r[w]))
        for r in rows for w in ("person_weight", "household_weight")
    )

    results = {
        "survey_count_reconciliation": reconcile(
            "survey_rows", input=counts["input"], accepted=counts["accepted"],
            duplicate=0, rejected=counts["rejected"], out_of_scope=0,
        ),
        "survey_record_id_unique": check_result(
            {"duplicate_record_id": len(rows) - len({r["record_id"] for r in rows})}, len(rows)
        ),
        "survey_amount_non_negative": check_result({
            "negative_or_null_amount": sum(
                1 for r in rows for c in config["columns"] if c["kind"] == "amount"
                and (r[f"{c['field']}_manwon"] is None or r[f"{c['field']}_manwon"] < 0)
            ),
            "krw_conversion_mismatch": sum(
                1 for r in rows for c in config["columns"] if c["kind"] == "amount"
                and r[f"{c['field']}_krw"] != r[f"{c['field']}_manwon"] * int(unit["multiplier"])
            ),
        }, len(rows)),
        # 승격 정책: 표본 행은 모두 필수 레코드다. 원천이 비었거나 1행이라도 거부되면
        # 실행은 failed로 남고 latest_success.json은 바뀌지 않는다 (거부 행은 위치·사유만 별도 기록).
        "survey_required_records": check_result({
            "empty_source": [] if counts["input"] else ["INPUT_EMPTY"],
            "rejected_required_rows": counts["rejected"],
        }, counts["input"]),
        "survey_weights_positive": check_result({
            "non_positive_weight": sum(1 for r in rows if not (r["person_weight"] > 0 and r["household_weight"] > 0)),
        }, len(rows)),
    }

    official = reproduce_official(rows, config) if rows else None

    stats = {
        "input_rows": counts["input"],
        "accepted_rows": counts["accepted"],
        "rejected_rows": counts["rejected"],
        "rejected_reasons": dict(Counter(r for x in rejected for r in x["reason_codes"])),
        "duplicate_row_groups": sum(1 for n in raw_groups.values() if n > 1),
        "rows_in_duplicate_groups": sum(n for n in raw_groups.values() if n > 1),
        "items_sum_exceeds_total_rows": sum(r["items_exceed_total"] for r in rows),
        "items_sum_equals_total_rows": sum(
            r["items_sum_manwon"] == r[f"{config['total_field']}_manwon"] for r in rows
        ),
        "total_zero_rows": sum(r[f"{config['total_field']}_manwon"] == 0 for r in rows),
        "zero_value_counts": {
            c["field"]: sum(r[f"{c['field']}_manwon"] == 0 for r in rows)
            for c in config["columns"] if c["kind"] == "amount"
        },
        "weight_sums": {
            w: round(sum(r[w] for r in rows), 3) for w in ("person_weight", "household_weight")
        },
        "weight_float_not_exact_roundtrip": weights_lossy,
        "official_table_reproduction": official,
    }
    return rows, rejected, results, stats, source_version


def reject_row(dataset_id, file_name, source_version, number, locator, reasons):
    """거부 행: 행 위치와 사유만 기록 (원자료 값 미포함)."""
    return {
        "source_dataset_id": dataset_id,
        "source_file_name": file_name,
        "source_version": source_version,
        "source_row_number": number,
        "source_locator": locator,
        "reason_codes": sorted(set(reasons)),
        "preprocessing_version": VERSION,
    }


def verify_parquet(path, rows, schema):
    """저장한 Parquet을 다시 읽어 전체 스키마와 모든 행·컬럼 값(식별자·금액·가중치 포함)이 같은지 확인한다."""
    check = pq.read_table(path)
    if not check.schema.equals(schema, check_metadata=False):
        raise ValueError("Parquet 저장 후 검증 실패: 스키마 불일치")
    if check.num_rows != len(rows):
        raise ValueError("Parquet 저장 후 검증 실패: 행 수 불일치")
    stored = check.to_pylist()
    for name in schema.names:
        if [r.get(name) for r in rows] != [s[name] for s in stored]:
            raise ValueError(f"Parquet 저장 후 검증 실패: 컬럼 값 불일치 ({name})")
    return True


def schema_summary(config, schema):
    descriptions = {
        "record_id": TRACKING_ID_NOTE,
        "survey_region_code": config["survey_region_note"],
        "items_sum_manwon": config["items_sum_note"],
        "items_exceed_total": "세부 7개 합계 > 총생활비 (WARNING만 표시, 값 수정 없음)",
        "duplicate_row_group_id": "15개 원문 값이 완전히 같은 행 묶음 ID (행은 모두 보존)",
        "person_weight": "가중치(WT)_모집단 기준(개인), 원문 그대로 float64 (446)",
        "household_weight": "가구가중치(WT)_모집단 기준(설계), 원문 그대로 float64 (447)",
    }
    for column in config["columns"]:
        if column["kind"] == "amount":
            note = column.get("definition", column["header"])
            descriptions[f"{column['field']}_manwon"] = f"{note} (만원, 원값)"
            descriptions[f"{column['field']}_krw"] = f"{note} (원 = 만원 × 10000)"
    return {
        "primary_key": ["record_id"],
        "fields": {
            f.name: {"type": str(f.type), "description": descriptions.get(f.name)} for f in schema
        },
    }


def run(args):
    config = load_config(args.config)
    output_dir = ensure_restricted_output(args.output_dir)
    input_path = Path(args.input)
    data = input_path.read_bytes()

    rows, rejected, results, stats, source_version = build(data, input_path.name, config)
    schema = arrow_schema(config)

    def write_parquet(path):
        table = pa.Table.from_pylist(rows, schema=schema)
        pq.write_table(table, path)
        verify_parquet(path, rows, schema)
        return len(rows)

    base_dir = output_dir / config["dataset_id"]
    config_hash = sha256_bytes(Path(args.config).read_bytes())

    result = finalize_run(
        base_dir,
        config["dataset_id"],
        {OUTPUT_NAME: write_parquet},
        results=results,
        schemas={OUTPUT_NAME: schema_summary(config, schema)},
        manifest_extra={
            "preprocessor": "data/preprocessing/preprocess_youth_life_survey_2024.py",
            "preprocessing_version": VERSION,
            "source_id": config["source_id"],
            "sharing_status": "restricted",
            "sharing_note": "MDIS 이용조건 확인 전: GitHub·공유 드라이브·외부 AI 서비스 업로드 금지",
            "input": {
                "file_name": input_path.name,
                "sha256": source_version,
                "bytes": len(data),
                "encoding": config["source_encoding"],
            },
            "config": {"path": "data/configs/youth_life_survey_2024.yaml", "sha256": config_hash},
            "survey": config["survey"],
            "amount_unit": config["amount_unit"],
            "weights": config["weights"],
            "tracking_id_note": TRACKING_ID_NOTE,
            "statistics": stats,
        },
        input_fingerprint=fingerprint(source_version, VERSION, config_hash),
        file_format="parquet",
        warnings=[
            f"세부 합계 > 총생활비 행 {stats['items_sum_exceeds_total_rows']}건 (WARNING만 표시)",
            f"완전 동일 행 묶음 {stats['duplicate_row_groups']}개 (삭제하지 않음)",
            "공식 표 산출 가중치 미확정 (official_table_weight_status=NOT_DETERMINED)",
        ],
        rejected=rejected,
        rejected_base=output_dir / "rejected" / config["dataset_id"],
        run_id=args.run_id,
    )

    print("\n=== YOUTH LIFE SURVEY 2024 PREPROCESSING ===")
    print(f"RUN ID: {result['run_id']} | STATUS: {result['status']} | VALIDATION: {result['report']['status']}")
    print(f"ROWS: input={stats['input_rows']:,} accepted={stats['accepted_rows']:,} rejected={stats['rejected_rows']:,}")
    print(f"ITEMS>TOTAL: {stats['items_sum_exceeds_total_rows']} | DUPLICATE GROUPS: {stats['duplicate_row_groups']}")
    official = stats["official_table_reproduction"] or {}
    for weight in ("household_weight", "person_weight"):
        if weight in official:
            print(f"OFFICIAL TABLE MATCH ({weight}): {official[weight]['matched']}/{official[weight]['compared']}")
    print(f"REPRODUCIBILITY: {result['report']['reproducibility']}")
    return 0 if result["status"] == "success" else 1


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="청년 삶 실태조사 2024 전처리 (MDIS, 제한 데이터)")
    parser.add_argument("--input", required=True, help="MDIS CSV 경로 (CP949)")
    parser.add_argument("--output-dir", required=True, help="레포 밖 제한 저장 위치")
    parser.add_argument("--config", default=str(CONFIG_PATH), help="메타데이터 YAML")
    parser.add_argument("--run-id", help="실행 ID 지정 (기본: 자동 생성)")
    return parser.parse_args(argv)


if __name__ == "__main__":
    sys.exit(run(parse_args()))
