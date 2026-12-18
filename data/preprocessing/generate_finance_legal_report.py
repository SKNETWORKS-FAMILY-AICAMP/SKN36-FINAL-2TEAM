import json
from pathlib import Path
from datetime import datetime, timezone, timedelta

from openpyxl import load_workbook

ROOT = Path(__file__).resolve().parents[1]
QA = ROOT / "storage/interim/_qa/finance_legal"

OUTPUT = QA / "finance_legal_preprocessing_report.md"

manifest = json.loads(
    (QA / "manifest.json").read_text(encoding="utf-8")
)
schema = json.loads(
    (QA / "schema.json").read_text(encoding="utf-8")
)
report = json.loads(
    (QA / "validation_report.json").read_text(encoding="utf-8")
)

summary = report["summary"]
quality = summary["quality_summary"]
total = summary["total_records"]

if report["structural_validation"] != "PASS":
    raise ValueError("Structural validation failed")

dictionary = QA / "finance_legal_data_dictionary.xlsx"

wb = load_workbook(dictionary, read_only=True, data_only=True)

try:
    rows = list(wb["컬럼 정의서"].values)
    dictionary_columns = len(rows) - 1
    review_required = sum(
        row[-1] == "검토 필요" for row in rows[1:]
    )
finally:
    wb.close()

if dictionary_columns != summary["total_columns"]:
    raise ValueError("Dictionary column count mismatch")

names = {
    "bok_base_rate": "한국은행 기준금리",
    "legal_conversion_articles": "법정 전월세전환율",
    "brokerage_laws": "중개보수 법령 및 조례",
    "brokerage_tables": "지역별 중개보수 요율표",
    "rental_laws": "임대차 관련 법령",
    "rental_documents": "법령 PDF 및 공식 해설집",
    "standard_contracts": "주택임대차 표준계약서",
    "rental_guidelines": "계약 확인사항 및 보도자료",
}

followups = {
    "BOK_OPTIONAL_FIELD_SEMANTICS_UNVERIFIED":
        "기준금리 선택 컬럼의 결측 의미 확인",
    "LAW_EFFECTIVE_END_DATE_UNVERIFIED":
        "법령 시행 종료일 확인",
    "CURRENT_LAW_EDITIONS_REQUIRED":
        "시행 예정 법령에 대응하는 현행 판본 확보",
    "BROKERAGE_EFFECTIVE_DATE_UNVERIFIED":
        "중개보수 요율표 적용 기간 검증",
    "PDF_IMAGE_CONTENT_PARTIALLY_UNVERIFIED":
        "PDF 이미지 내부 내용 추가 검토",
    "CONTRACT_STATIC_LAYOUT_REVIEW_REQUIRED":
        "표준계약서 정적 양식 및 특수문자 검토",
    "MANUAL_TRANSCRIPTION_REVIEW_REQUIRED":
        "수동 전사 체크리스트 독립 검증",
    "QR_DESTINATION_UNVERIFIED":
        "QR코드 연결 주소 확인",
    "POLICY_IMPLEMENTATION_UNVERIFIED":
        "보도자료 정책 실제 시행 여부 확인",
    "REJECTED_RECORD_ACCOUNTING_NOT_IMPLEMENTED":
        "격리 로그와 전처리 코드 연동 및 건수 정산",
}

now = datetime.now(
    timezone(timedelta(hours=9))
).strftime("%Y-%m-%d %H:%M")

lines = [
    "# 본가탈출 금융 및 법률 데이터 전처리 결과 보고서",
    "",
    f"- 작성일: {now} KST",
    "- 프로젝트: SKN36기 최종 프로젝트 2팀",
    "- 담당자: 안효원",
    "- 관련 이슈: #17",
    "- 보고서 버전: 1.0.0",
    "",
    "## 1. 작업 목적",
    "",
    "독립생활 설계, 주거지 추천, 계약 도우미 서비스에 "
    "활용할 금융 및 법률 데이터를 표준화하고 "
    "원본 추적성과 재현성을 확보한다.",
    "",
    "## 2. 전처리 범위",
    "",
    "- 원본 데이터 구조 분석",
    "- 컬럼 및 데이터 타입 표준화",
    "- 결측값 상태 관리",
    "- 식별키 생성 및 중복 검증",
    "- 금리, 금액 및 요율 단위 정제",
    "- 법령 원문 및 계층 구조 보존",
    "- PDF 텍스트, 표, 이미지 위치 정보 추출",
    "- 원본 추적 정보 관리",
    "",
    "데이터 간 통합, 파생변수 계산, RAG 청킹, "
    "임베딩, DB 적재는 이번 범위에서 제외한다.",
    "",
    "## 3. 데이터셋별 전처리 결과",
    "",
    "| 데이터셋 | 원본 | 정제 파일 | 레코드 | PASS | WARNING | FAIL | 버전 |",
    "|---|---:|---:|---:|---:|---:|---:|---|",
]

for d in manifest["datasets"]:
    name = names.get(
        d["source_dataset_id"],
        d["source_dataset_id"]
    )
    q = d["quality_summary"]
    version = ", ".join(d["preprocessing_versions"])

    lines.append(
        f"| {name} | {len(d['source_files'])} | "
        f"{len(d['output_files'])} | "
        f"{d['record_count']:,} | "
        f"{q['PASS']:,} | {q['WARNING']:,} | "
        f"{q['FAIL']:,} | {version} |"
    )

lines.extend([
    "",
    "※ 원본 파일 수는 데이터셋 간 공유 파일이 "
    "포함되므로 단순 합계와 실제 고유 파일 수가 다르다.",
    "",
    "## 4. 전체 품질 현황",
    "",
    "| 검증 항목 | 결과 |",
    "|---|---:|",
    f"| 데이터셋 | {summary['datasets']}종 |",
    f"| 고유 원본 파일 | {summary['source_files']}개 |",
    f"| 정제 파일 | {summary['output_files']}개 |",
    f"| 전체 레코드 | {total:,}건 |",
    f"| 전체 컬럼 합계 | {summary['total_columns']:,}개 |",
    f"| PASS | {quality['PASS']:,}건 |",
    f"| WARNING | {quality['WARNING']:,}건 |",
    f"| FAIL | {quality['FAIL']:,}건 |",
    f"| PASS 비율 | {quality['PASS'] / total:.2%} |",
    f"| WARNING 비율 | {quality['WARNING'] / total:.2%} |",
    "| 전역 식별키 중복 | 0건 |",
    f"| 구조 검증 오류 | {summary['error_count']}건 |",
    "",
    "## 5. 정합성 및 재현성 검증",
    "",
    "| 검증 항목 | 검증 대상 | 결과 |",
    "|---|---|---|",
    "| 원본 SHA-256 및 추적 경로 | 17,676건 | PASS |",
    "| 금융 수치 정합성 | 10,104건 | PASS |",
    "| 법령 원문 정합성 | 3,579건 | PASS |",
    "| PDF 추출 정합성 | 3,993건 | PASS |",
    "| 전처리 재실행 | 코드 8개 | PASS |",
    "| 정제 파일 재현성 | 22/22개 일치 | PASS |",
    "| 개인정보 패턴 검사 | 검출 430건, 오탐 430건 | PASS |",
    "| API 인증정보 패턴 검사 | 검출 0건 | PASS |",
    "",
    "위 결과는 이전 작업자의 실행 로그에 근거한다. "
    "정규표현식 기반 개인정보 검사는 모든 민감정보의 "
    "부재를 보증하지 않는다.",
    "",
    "## 6. PDF 데이터 보완",
    "",
    "- 원본 PDF: 9개",
    "- 전체 페이지: 124개",
    "- 텍스트 블록: 3,785개",
    "- 표: 30개",
    "- 별도 이미지 참조 레코드: 45개",
    "- OCR 후보 시각 검토: 10페이지",
    "- 추가 추출 불필요: 8페이지",
    "- 수동 전사 보완: 2페이지",
    "- 기본 체크리스트: 13개 항목",
    "- 심화 체크리스트: 12개 항목",
    "- 수동 전사 독립 검증: 미완료",
    "",
    "시각 검토 결과는 원본 SHA-256과 연결하여 "
    "동일 판본에만 적용한다.",
    "",
    "## 7. 남은 품질 경고",
    "",
])

for d in report["datasets"]:
    name = names.get(
        d["source_dataset_id"],
        d["source_dataset_id"]
    )

    lines.extend([
        f"### {name}",
        "",
        "| 경고 원인 | 발생 건수 |",
        "|---|---:|",
    ])

    for reason, count in d["warning_reasons"].items():
        lines.append(f"| {reason} | {count:,} |")

    lines.append("")

lines.extend([
    "※ 하나의 레코드에 여러 경고가 포함될 수 있다.",
    "",
    "## 8. 후속 관리사항",
    "",
])

for item in report["unresolved_items"]:
    lines.append(f"- {followups.get(item, item)}")

lines.extend([
    f"- 컬럼 설명 검토 필요: {review_required:,}개",
    "",
    "## 9. 격리 데이터 관리",
    "",
    "- 격리 사유 코드 10종 정의",
    "- 격리 로그 공통 모듈 작성",
    "- rejected_records.jsonl 초기화",
    "- 기존 전처리 코드의 자동 격리 연동은 미구현",
    "- 원본 대비 정상·중복·격리·제외 건수 정산 미완료",
    "",
    "## 10. 관리 산출물",
    "",
    "| 산출물 | 상태 |",
    "|---|---|",
    "| manifest.json | 생성 완료 |",
    "| schema.json | 생성 완료 |",
    "| validation_report.json | 생성 완료 |",
    "| rejected_records.jsonl | 초기화 완료 |",
    "| finance_legal_data_dictionary.xlsx | 생성 완료 |",
    "| finance_legal_preprocessing_report.md | 생성 완료 |",
    "",
    "## 11. 최종 판정",
    "",
    "- 구조적 정합성: PASS",
    "- 원본 추적 무결성: PASS",
    "- 데이터 재현성: PASS",
    "- 서비스 활용 가능 상태: CONDITIONAL",
    "",
    "구조적 전처리 및 자동 검증은 완료되었다. "
    "단, 미해결 품질 경고는 후속 관리 대상으로 유지하며 "
    "법률 및 금융 서비스에 적용하기 전 별도 검증한다.",
    "",
    "## 12. 다음 작업",
    "",
    "- 데이터 핸들링 및 데이터셋 연결",
    "- 금융 계산 로직 구현",
    "- PostgreSQL 및 pgvector 저장 구조 설계",
    "- Hybrid RAG 청킹 및 검색 구조 설계",
    "- 데이터 갱신 파이프라인 구축",
])

OUTPUT.write_text(
    "\n".join(lines) + "\n",
    encoding="utf-8"
)

print("=== PREPROCESSING REPORT GENERATION ===")
print(f"DATASETS: {summary['datasets']}")
print(f"RECORDS: {total:,}")
print(f"COLUMNS: {dictionary_columns:,}")
print(f"DESCRIPTION REVIEW REQUIRED: {review_required}")
print(f"OUTPUT: {OUTPUT}")
print("GENERATION: PASS")
