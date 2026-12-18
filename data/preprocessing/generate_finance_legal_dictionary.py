import json
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Font, Border, Side, Alignment
from openpyxl.utils import get_column_letter

ROOT = Path(__file__).resolve().parents[1]
QA = ROOT / "storage/interim/_qa/finance_legal"

OUTPUT = QA / "finance_legal_data_dictionary.xlsx"

manifest = json.loads(
    (QA / "manifest.json").read_text(encoding="utf-8")
)
schema = json.loads(
    (QA / "schema.json").read_text(encoding="utf-8")
)
report = json.loads(
    (QA / "validation_report.json").read_text(encoding="utf-8")
)

DESCRIPTIONS = {
    "record_id": "정제 레코드 고유 식별자",
    "source_dataset_id": "원천 데이터셋 식별자",
    "source_file_name": "원본 파일명",
    "source_record_id": "원천 레코드 식별자",
    "source_row_number": "원본 행 번호",
    "source_locator": "원본 데이터 내부 위치",
    "source_version": "원본 파일 SHA-256",
    "source_provider": "원천 데이터 제공기관",
    "source_url": "원천 데이터 참조 URL",
    "source_collected_at": "원천 데이터 수집 시각",
    "collected_at": "데이터 수집 시각",
    "preprocessing_version": "전처리 코드 버전",
    "quality_status": "레코드 품질 상태",
    "quality_warnings": "데이터 품질 경고 목록",

    "stat_code": "한국은행 통계표 코드",
    "stat_name": "한국은행 통계표 명칭",
    "item_code": "통계 항목 코드",
    "item_name": "통계 항목 명칭",
    "unit_name": "원천 데이터 단위",
    "base_date": "기준금리 관측 기준일",
    "base_rate": "기준금리 비율값(0.035 = 3.5%)",
    "wgt": "원천 통계 가중치",

    "law_id": "법령 식별자",
    "law_mst": "법령 판본 일련번호",
    "law_key": "원천 법령 키",
    "law_name": "법령명",
    "law_type": "법령 유형",
    "law_metadata": "원천 법령 메타데이터",
    "ordinance_mst": "자치법규 일련번호",
    "edition_id": "법령 또는 조례 판본 식별자",
    "jurisdiction": "법령 적용 관할",
    "article_code": "조문 코드",
    "article_key": "원천 조문 식별키",
    "article_title": "조문 제목",
    "article_text": "조문 본문",
    "article_structure": "항·호·목을 포함한 원천 조문 구조",
    "article_order": "조문 또는 전문의 순서",
    "article_effective_from": "개별 조문 시행일",
    "promulgated_at": "공포일",
    "promulgation_number": "공포번호",
    "effective_from": "법령 또는 규정 시행 시작일",
    "effective_to": "시행 종료일",
    "edition_effective_state": "수집일 기준 판본 시행일 도래 상태",
    "article_effective_state": "수집일 기준 조문 시행일 도래 상태",
    "addenda": "부칙 원문",
    "addendum_key": "부칙 식별키",
    "addendum_text": "부칙 본문",
    "addendum_structure": "부칙 원천 구조",
    "appendix_key": "별표 식별키",
    "appendix_title": "별표 제목",
    "appendix_text": "별표 본문",
    "appendix_structure": "별표 원천 구조",
    "amendment_text": "개정문",
    "amendment_reason": "제·개정 이유",
    "amendment_structure": "원천 개정문 또는 개정 이유 구조",

    "region_name": "적용 지역명",
    "property_type": "주택·오피스텔 등 부동산 유형",
    "transaction_type": "매매·교환·임대차 등 거래 유형",
    "transaction_amount_min": "거래금액 하한(원)",
    "transaction_amount_max": "거래금액 상한(원)",
    "min_inclusive": "하한 금액 포함 여부",
    "max_inclusive": "상한 금액 포함 여부",
    "max_commission_rate": "중개보수 상한요율 비율값",
    "commission_limit": "중개보수 한도액(원)",
    "exclusive_area_max_m2": "전용면적 상한(㎡)",
    "applicable_condition": "요율 적용 조건",
    "currency": "통화 단위",
    "rate_unit": "요율 표현 단위",
    "source_cell_locations": "원본 요율표 셀 위치",

    "document_id": "문서 식별자",
    "document_version": "문서 판본 식별값",
    "document_type": "문서 유형",
    "document_title": "문서 제목",
    "published_at": "문서 발행일",
    "page_count": "전체 PDF 페이지 수",
    "page_number": "실제 PDF 페이지 번호",
    "page_width": "페이지 너비",
    "page_height": "페이지 높이",
    "rotation": "페이지 회전 각도",
    "pdf_metadata": "PDF 원천 메타데이터",
    "file_size": "원본 파일 크기(바이트)",
    "bbox": "PDF 객체의 위치 좌표",
    "coordinate_unit": "PDF 좌표 단위",
    "coordinate_system": "PDF 좌표계",
    "character_count": "추출된 문자 수",
    "text_block_count": "텍스트 블록 수",
    "block_number": "PDF 원천 블록 번호",
    "block_order": "텍스트 블록 추출 순서",
    "raw_text": "정제 전 추출 텍스트",
    "text": "정제된 텍스트",
    "table_count": "탐지된 표 수",
    "table_number": "페이지 내 표 순서",
    "row_count": "표의 행 수",
    "column_count": "표의 열 수",
    "cells": "표 셀 추출 결과",
    "cell_bboxes": "표 셀의 위치 좌표",
    "image_count": "페이지 이미지 수",
    "image_number": "페이지 내 이미지 순서",
    "image_xref": "PDF 이미지 객체 참조 번호",
    "image_digest": "이미지 식별용 해시",
    "image_width": "이미지 너비",
    "image_height": "이미지 높이",
    "image_text": "이미지에서 추출한 텍스트",
    "image_locations": "페이지 내 이미지 위치 정보",

    "ocr_candidate": "자동 OCR 검토 후보 여부",
    "ocr_required": "시각 검토 후 OCR 등 추가 추출 필요 여부",
    "page_type": "시각 검토로 확인한 페이지 유형",
    "visual_review_required": "시각 검토 필요 여부",
    "visual_review_status": "시각 검토 상태",
    "visual_review_reason": "시각 검토 판단 근거",
    "supplement_required": "추가 내용 확보 필요 여부",
    "supplement_status": "추가 추출 처리 상태",
    "supplement_method": "추가 내용 확보 방식",
    "supplement_review_status": "보완 내용 검증 상태",
    "supplement_source_locator": "보완 데이터 원천 위치",
    "supplement_title": "보완 자료 제목",
    "supplement_rows": "보완한 체크리스트 항목 배열",
    "header_footer_candidate": "반복 머리말·꼬리말 후보 여부",
    "checklist_candidate": "체크리스트 텍스트 블록 후보 여부",
    "page_number_mismatch": "인쇄 페이지 번호 불일치 여부",
    "normative_authority": "법적 규범 문서 여부",
    "policy_implementation_status": "정책 시행 확인 상태",
}

for i in range(2, 5):
    DESCRIPTIONS[f"item_code{i}"] = f"원천 통계 {i}단계 항목 코드"
    DESCRIPTIONS[f"item_name{i}"] = f"원천 통계 {i}단계 항목 명칭"


def describe(name):
    if name in DESCRIPTIONS:
        return DESCRIPTIONS[name]

    if name.endswith("_status"):
        base = name[:-7]

        if base in DESCRIPTIONS:
            return DESCRIPTIONS[base] + " 상태"

    if name.endswith("_raw"):
        base = name[:-4]

        if base in DESCRIPTIONS:
            return DESCRIPTIONS[base] + " 원문값"

    return "의미 확인 필요"


wb = Workbook()
wb.remove(wb.active)


def sheet(name, headers):
    ws = wb.create_sheet(name)
    ws.append(headers)
    return ws


# 1. 데이터셋 요약
ws = sheet("데이터셋 요약", [
    "데이터셋 ID", "원본 파일 수", "정제 파일 수",
    "레코드 수", "전처리 버전", "PASS", "WARNING", "FAIL"
])

for d in manifest["datasets"]:
    q = d["quality_summary"]

    ws.append([
        d["source_dataset_id"],
        len(d["source_files"]),
        len(d["output_files"]),
        d["record_count"],
        ", ".join(d["preprocessing_versions"]),
        q["PASS"], q["WARNING"], q["FAIL"]
    ])


# 2. 파일별 스키마
ws = sheet("파일별 스키마", [
    "데이터셋 ID", "파일명", "형식",
    "레코드 수", "컬럼 수", "기본키"
])

for s in schema["schemas"]:
    ws.append([
        s["source_dataset_id"],
        s["file_name"],
        s["format"],
        s["record_count"],
        s["column_count"],
        ", ".join(s["primary_key"])
    ])


# 3. 컬럼 정의서
ws = sheet("컬럼 정의서", [
    "데이터셋 ID", "파일명", "순번", "컬럼명", "컬럼 설명",
    "관측 타입", "Arrow 타입", "NULL 건수",
    "미존재 건수", "NULL 비율", "미존재 비율",
    "기본키 여부", "정의 상태"
])

column_count = 0
unverified = 0

for s in schema["schemas"]:
    for i, c in enumerate(s["columns"], 1):
        name = c["column_name"]
        description = describe(name)

        pending = description == "의미 확인 필요"
        unverified += int(pending)

        ws.append([
            s["source_dataset_id"],
            s["file_name"],
            i,
            name,
            description,
            ", ".join(c["data_types"]) or "null only",
            c.get("arrow_type"),
            c["null_count"],
            c["missing_count"],
            c["null_rate"],
            c["missing_rate"],
            "Y" if c["primary_key"] else "N",
            "검토 필요" if pending else "초안"
        ])

        column_count += 1

for row in range(2, ws.max_row + 1):
    ws.cell(row, 10).number_format = "0.00%"
    ws.cell(row, 11).number_format = "0.00%"


# 4. 중첩 JSON 구조
ws = sheet("중첩 구조", [
    "데이터셋 ID", "파일명", "필드 경로", "관측 타입"
])


def flatten(node, path):
    yield path, ", ".join(node.get("data_types", []))

    for name, child in node.get("properties", {}).items():
        yield from flatten(child, f"{path}.{name}")

    if "items" in node:
        yield from flatten(node["items"], path + "[]")


for s in schema["schemas"]:
    for c in s["columns"]:
        if c["nested_schema"]:
            for path, types in flatten(
                c["nested_schema"], c["column_name"]
            ):
                ws.append([
                    s["source_dataset_id"],
                    s["file_name"],
                    path,
                    types
                ])


# 5. 품질 검증
ws = sheet("품질 검증", [
    "데이터셋 ID", "품질 경고", "발생 건수"
])

for d in report["datasets"]:
    for reason, count in d["warning_reasons"].items():
        ws.append([
            d["source_dataset_id"],
            reason,
            count
        ])


# 6. 후속 관리사항
ws = sheet("후속 관리사항", [
    "관리 코드", "상태"
])

for item in report["unresolved_items"]:
    ws.append([item, "후속 검토 필요"])


# 공통 서식: 흰색 배경, 검정 글씨, 테두리
line = Side(style="thin", color="D0D0D0")

for ws in wb.worksheets:
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions

    for row in ws.iter_rows():
        for cell in row:
            if isinstance(cell.value, str):
                cell.data_type = "s"

            cell.font = Font(
                name="맑은 고딕",
                size=10,
                bold=cell.row == 1,
                color="000000"
            )

            cell.border = Border(
                left=line, right=line,
                top=line, bottom=line
            )

            cell.alignment = Alignment(
                vertical="center",
                wrap_text=True
            )

    for column in ws.columns:
        width = max(
            len(str(c.value or ""))
            for c in column
        )

        ws.column_dimensions[
            get_column_letter(column[0].column)
        ].width = min(max(width + 4, 14), 55)

    ws.row_dimensions[1].height = 25


if column_count != schema["summary"]["total_columns"]:
    raise ValueError("Column count mismatch")

if len(schema["schemas"]) != 22:
    raise ValueError("Schema file count mismatch")

wb.save(OUTPUT)

print("=== DATA DICTIONARY GENERATION ===")
print(f"SHEETS: {len(wb.worksheets)}")
print(f"DATASETS: {len(manifest['datasets'])}")
print(f"FILES: {len(schema['schemas'])}")
print(f"COLUMNS: {column_count}")
print(f"DESCRIPTION REVIEW REQUIRED: {unverified}")
print(f"OUTPUT: {OUTPUT}")
print("GENERATION: PASS")
