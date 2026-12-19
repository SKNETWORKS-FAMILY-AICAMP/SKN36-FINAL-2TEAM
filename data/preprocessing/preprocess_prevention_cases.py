"""WBS-045 피해예방 사례 전처리 실행 진입점 (Issue #80).

판례·생활법령·백문백답·공식 PDF를 한 실행(run)으로 묶어
data/storage/interim/legal/prevention_cases/runs/{run_id}/ 에 저장하고,
전체 검증을 통과하면 prevention_cases/latest_success.json을 교체한다.

실행 예 (레포 루트에서):
  # 수집기 최신 성공 실행을 입력으로 사용 (권장)
  python -m data.preprocessing.preprocess_prevention_cases \
      --precedents data/storage/raw/legal/prevention_cases/precedents \
      --lifelaw    data/storage/raw/legal/prevention_cases/life_law \
      --qa         data/storage/raw/legal/prevention_cases/qa \
      --pdfs       data/storage/raw/legal/prevention_cases/pdfs

  # 기존 스냅샷 ZIP으로 코드 검증 (LEGACY_SNAPSHOT으로 표시되며 최신 원천이 아님)
  python -m data.preprocessing.preprocess_prevention_cases \
      --legacy-zip <기존 스냅샷 ZIP 경로> --pdfs <수집기 pdfs 경로>

입력 경로는 인자로만 받는다 (사용자 절대 경로를 코드에 고정하지 않음).
"""

import argparse
import re
import sys
from pathlib import Path

from data.preprocessing import (
    preprocess_prevention_lifelaw as lifelaw,
    preprocess_prevention_pdfs as pdfs,
    preprocess_prevention_precedents as precedents,
    preprocess_prevention_qa as qa,
)
from data.common.manifest import LATEST_SUCCESS
from data.preprocessing.prevention_living_common import (
    LEGACY_POINTER,
    STORAGE,
    finalize_run,
    fingerprint,
    known_secrets,
    open_source,
    sha256_bytes,
    used_files_entry,
)

DATASET_ID = "prevention_cases"
SOURCE_SECRET = re.compile(rb"(?i)(?:OC|serviceKey)=([^&\"'\s<>]+)")

DESCRIPTIONS = {
    **precedents.DESCRIPTIONS,
    **lifelaw.DESCRIPTIONS,
    **qa.DESCRIPTIONS,
    **pdfs.DESCRIPTIONS,
    "record_id": "레코드 식별자: SHA256(source_dataset_id|원천 고유 키). 실행이 달라도 같은 입력이면 같다",
    "source_dataset_id": "원천 데이터셋 ID (sources.yaml source_id)",
    "source_record_id": "원천이 제공한 식별자 (또는 후보 키)",
    "source_file_name": "원천 내부 상대 경로",
    "source_row_number": "원천 배열 안 순번 (1부터, 해당 없으면 NULL)",
    "source_locator": "원천 위치 (파일#항목 또는 page:N/block:B)",
    "source_version": "원천 파일 SHA256",
    "preprocessing_version": "전처리 규칙 버전",
    "quality_status": "PASS / WARNING / FAIL",
    "quality_warnings": "품질 경고 코드 목록",
    "source_collection_type": "COLLECTOR_RUN(수집기 실행) 또는 LEGACY_SNAPSHOT(기존 스냅샷, 최신 아님)",
    "pii_review_status": "개인정보 사람 검토 상태 (자동 점검만 수행: HUMAN_REVIEW_PENDING)",
    "service_use_status": "서비스 사용 가능 여부 (개인정보 검토 전: BLOCKED_PENDING_PII_REVIEW)",
    "pii_candidate_count": "실명 후보 패턴 건수 (문자열은 기록하지 않음)",
    "pii_confirmed_pattern_counts": "확정 패턴(주민등록번호·휴대전화·이메일) 건수",
}


def source_secrets(bundles):
    """원천 파일에 남은 실제 인증값 (REMOVED 제외). 값은 출력하지 않는다."""
    found = set()
    for bundle in bundles:
        for file in bundle.files:
            if file.name.lower().endswith((".json", ".txt", ".html")):
                for match in SOURCE_SECRET.finditer(file.data):
                    value = match.group(1).decode("utf-8", "replace")
                    if value != "REMOVED":
                        found.add(value)
    return found


def source_info(bundle, used):
    info = {k: v for k, v in bundle.info.items() if k != "collector_documents"}
    info["used_files"] = used_files_entry(used)
    info["used_file_count"] = len({f.name for f in used})
    info["ignored_file_count"] = bundle.info["file_count"] - info["used_file_count"]
    return info


def run(args):
    legacy = args.legacy or bool(args.legacy_zip)
    paths = {
        "precedents": args.precedents or args.legacy_zip,
        "lifelaw": args.lifelaw or args.legacy_zip,
        "qa": args.qa or args.legacy_zip,
        "pdfs": args.pdfs,
    }
    missing = [name for name, path in paths.items() if not path]
    if missing:
        raise SystemExit(f"입력 경로 필요: {', '.join(missing)}")

    cache = {}

    def load(path, allow_legacy=True):
        key = str(Path(path).resolve())
        if key not in cache:
            cache[key] = open_source(path, legacy=legacy and allow_legacy)
        return cache[key]

    bundles = {
        "precedents": load(paths["precedents"]),
        "lifelaw": load(paths["lifelaw"]),
        "qa": load(paths["qa"]),
        # PDF는 발행일·수집일 정보가 manifest에만 있으므로 수집기 경로만 허용
        "pdfs": load(paths["pdfs"], allow_legacy=False),
    }

    scope = lifelaw.required_scope()

    built = {
        "precedents": precedents.build(bundles["precedents"]),
        "lifelaw": lifelaw.build(bundles["lifelaw"], scope=scope),
        "qa": qa.build(bundles["qa"]),
        "pdfs": pdfs.build(bundles["pdfs"]),
    }

    outputs, results, rejected, stats, sources = {}, {}, [], {}, {}
    for name, (files, rows_rejected, checks, part_stats, used) in built.items():
        outputs.update(files)
        results.update(checks)
        rejected.extend(rows_rejected)
        stats[name] = part_stats
        sources[name] = source_info(bundles[name], used)

    warnings = []
    legacy_sources = [n for n, b in bundles.items() if b.info.get("legacy_snapshot")]
    if legacy_sources:
        warnings.append(f"LEGACY_SNAPSHOT 입력 사용 (최신 원천 아님): {', '.join(legacy_sources)}")
    if stats["precedents"]["orphan_detail_count"]:
        warnings.append(f"목록에 없는 판례 본문 파일 {stats['precedents']['orphan_detail_count']}건")
    warnings.append("개인정보 자동 점검만 수행: 사람 검토 전이므로 서비스 사용 불가 (service_use_status)")
    if any(not r["license_status"] == "MARKED_IN_DOCUMENT" for r in outputs["prevention_document_metadata_cleaned.jsonl"]):
        warnings.append("이용조건 미확인 PDF 포함 (license_status=UNCONFIRMED)")
    warnings.append("PDF 서비스 활용·가공 허용 범위 미확인: 모든 PDF 레코드 RAG·서비스 미승격 (service_use_status)")

    review_hash = sha256_bytes(pdfs.REVIEW_PATH.read_bytes())
    input_fingerprint = fingerprint(
        {n: s["used_files"] for n, s in sources.items()},
        {"precedents": precedents.VERSION, "lifelaw": lifelaw.VERSION, "qa": qa.VERSION, "pdfs": pdfs.VERSION},
        {"pdf_review_sha256": review_hash, "lifelaw_scope": sorted(scope) if scope else None},
    )

    secrets = known_secrets(source_secrets(bundles.values()))
    # 기존 스냅샷이 하나라도 포함되면 최신 포인터(latest_success.json)를 건드리지 않는다
    pointer_name = LEGACY_POINTER if legacy_sources else LATEST_SUCCESS
    output_root = Path(args.output_root)

    result = finalize_run(
        output_root / "interim" / "legal" / DATASET_ID,
        DATASET_ID,
        outputs,
        results=results,
        manifest_extra={
            "preprocessor": "data/preprocessing/preprocess_prevention_cases.py",
            "preprocessing_versions": {
                "precedents": precedents.VERSION, "lifelaw": lifelaw.VERSION,
                "qa": qa.VERSION, "pdfs": pdfs.VERSION,
            },
            "source_collection_types": {n: b.info["source_collection_type"] for n, b in bundles.items()},
            "legacy_snapshot_sources": legacy_sources,
            "sources": sources,
            "pdf_review_file": {"path": "data/preprocessing/prevention_pdf_page_reviews.json", "sha256": review_hash},
            "statistics": stats,
            "rejected_count": len(rejected),
            "pii_policy": "확정 패턴(주민등록번호·휴대전화·이메일)은 레코드 전체(중첩 포함)에서 마스킹, 실명 후보는 건수만 기록하고 검토 필요 표시",
            "pointer_scope": "LEGACY" if legacy_sources else "CURRENT",
        },
        input_fingerprint=input_fingerprint,
        descriptions=DESCRIPTIONS,
        secrets=secrets,
        warnings=warnings,
        rejected=rejected,
        rejected_base=output_root / "rejected" / "legal" / DATASET_ID,
        run_id=args.run_id,
        pointer_name=pointer_name,
    )

    print("\n=== PREVENTION CASES PREPROCESSING ===")
    print(f"RUN ID: {result['run_id']} | STATUS: {result['status']} | VALIDATION: {result['report']['status']}")
    print(f"POINTER: {pointer_name}" + (" (갱신)" if result["status"] == "success" else " (변경 없음)"))
    for name, count in result["counts"].items():
        print(f"  {name}: {count:,}")
    failed = {k: v["errors"] for k, v in results.items() if v["status"] != "PASS"}
    print(f"FAILED CHECKS: {failed or 'none'}")
    print(f"REPRODUCIBILITY: {result['report']['reproducibility']}")
    print(f"REJECTED: {len(rejected)}")
    print(f"SOURCES: { {n: b.info['source_collection_type'] for n, b in bundles.items()} }")
    return 0 if result["status"] == "success" else 1


def parse_args(argv=None):
    parser = argparse.ArgumentParser(description="WBS-045 피해예방 사례 전처리")
    parser.add_argument("--precedents", help="수집기 precedents 경로 / 실행 폴더 / ZIP / 폴더")
    parser.add_argument("--lifelaw", help="수집기 life_law 경로 / 실행 폴더 / ZIP / 폴더")
    parser.add_argument("--qa", help="수집기 qa 경로 / 실행 폴더 / ZIP / 폴더")
    parser.add_argument("--pdfs", help="수집기 pdfs 경로 또는 실행 폴더 (manifest 필수)")
    parser.add_argument("--legacy-zip", help="기존 스냅샷 ZIP (판례·생활법령·백문백답 공통, LEGACY_SNAPSHOT 표시)")
    parser.add_argument("--legacy", action="store_true", help="manifest 없는 입력을 기존 스냅샷으로 표시")
    parser.add_argument("--output-root", default=str(STORAGE), help="저장 루트 (기본: data/storage)")
    parser.add_argument("--run-id", help="실행 ID 지정 (기본: 자동 생성)")
    return parser.parse_args(argv)


if __name__ == "__main__":
    sys.exit(run(parse_args()))
