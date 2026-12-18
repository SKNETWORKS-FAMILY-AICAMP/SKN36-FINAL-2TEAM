
from pathlib import Path
from collections import Counter

import pandas as pd


# ==================================================
# 1. 데이터 경로 설정
# ==================================================

ROOT_DIR = Path(__file__).resolve().parents[2]

RAW_DIR = (
    ROOT_DIR
    / "data"
    / "raw"
    / "D07_infrastructure"
    / "stores"
)

# 한 번에 읽을 데이터 행 수
CHUNK_SIZE = 100_000

# 핵심 수집 컬럼
REQUIRED_COLUMNS = [
    "상가업소번호",
    "상호명",
    "상권업종대분류코드",
    "상권업종대분류명",
    "상권업종중분류코드",
    "상권업종중분류명",
    "상권업종소분류코드",
    "상권업종소분류명",
    "시도명",
    "시군구명",
    "행정동코드",
    "행정동명",
    "도로명주소",
    "경도",
    "위도"
]


# ==================================================
# 2. CSV 파일 목록 조회
# ==================================================

def find_csv_files():

    files = sorted(RAW_DIR.rglob("*.csv"))

    if not files:
        raise FileNotFoundError(
            f"상가정보 CSV 파일이 없습니다: {RAW_DIR}"
        )

    print("\n[원본 파일 목록]")
    print(f"전체 CSV 파일 수: {len(files)}개")

    for idx, file in enumerate(files, start=1):

        size_mb = file.stat().st_size / (1024 ** 2)

        print(
            f"{idx}. {file.name} "
            f"({size_mb:,.2f} MB)"
        )

    return files


# ==================================================
# 3. CSV 인코딩 확인
# ==================================================

def detect_encoding(file_path):

    encodings = [
        "utf-8-sig",
        "cp949",
        "euc-kr"
    ]

    for encoding in encodings:

        try:

            pd.read_csv(
                file_path,
                encoding=encoding,
                dtype=str,
                nrows=100
            )

            return encoding

        except UnicodeDecodeError:
            continue

    raise ValueError(
        f"인코딩 확인 실패: {file_path.name}"
    )


# ==================================================
# 4. 핵심 컬럼 검증
# ==================================================

def validate_columns(columns):

    missing_columns = [
        col for col in REQUIRED_COLUMNS
        if col not in columns
    ]

    if missing_columns:

        print("\n[누락된 핵심 컬럼]")

        for col in missing_columns:
            print(f"- {col}")

    else:

        print("핵심 컬럼 검증: 정상")

    return missing_columns


# ==================================================
# 5. 개별 파일 데이터 검사
# ==================================================

def inspect_file(file_path):

    encoding = detect_encoding(file_path)

    print(f"\n파일명: {file_path.name}")
    print(f"인코딩: {encoding}")

    # 전체 데이터를 메모리에 올리지 않고
    # 일정한 행 수 단위로 읽기
    reader = pd.read_csv(
        file_path,
        encoding=encoding,
        dtype=str,
        chunksize=CHUNK_SIZE
    )

    total_rows = 0
    columns = []
    missing_columns = []

    null_counts = Counter()
    region_counts = Counter()
    category_counts = Counter()
    subcategory_counts = Counter()

    coordinate_missing = 0

    for idx, chunk in enumerate(reader):

        if idx == 0:

            columns = chunk.columns.tolist()

            print("\n[컬럼 목록]")
            print(columns)

            missing_columns = validate_columns(columns)

            print("\n[데이터 미리보기]")

            preview_columns = [
                col for col in [
                    "상가업소번호",
                    "상호명",
                    "시도명",
                    "상권업종소분류명",
                    "경도",
                    "위도"
                ]
                if col in chunk.columns
            ]

            print(
                chunk[preview_columns]
                .head(3)
                .to_string(index=False)
            )

        total_rows += len(chunk)

        # 컬럼별 결측치 집계
        null_counts.update(
            chunk.isnull().sum().to_dict()
        )

        # 지역별 데이터 개수 집계
        if "시도명" in chunk.columns:

            region_counts.update(
                chunk["시도명"]
                .fillna("(결측)")
                .value_counts()
                .to_dict()
            )

        # 업종 대분류 집계
        if "상권업종대분류명" in chunk.columns:

            category_counts.update(
                chunk["상권업종대분류명"]
                .fillna("(결측)")
                .value_counts()
                .to_dict()
            )

        # 업종 소분류 집계
        if "상권업종소분류명" in chunk.columns:

            subcategory_counts.update(
                chunk["상권업종소분류명"]
                .fillna("(결측)")
                .value_counts()
                .to_dict()
            )

        # 위도 또는 경도가 누락된 행 확인
        if {"위도", "경도"}.issubset(chunk.columns):

            coordinate_missing += int(
                chunk[["위도", "경도"]]
                .isnull()
                .any(axis=1)
                .sum()
            )

    print("\n[파일별 수집 결과]")
    print(f"전체 행 수: {total_rows:,}")
    print(f"전체 컬럼 수: {len(columns)}개")

    print("\n[지역별 데이터 수]")

    for region, count in region_counts.items():
        print(f"{region}: {count:,}건")

    print("\n[결측치가 존재하는 컬럼]")

    has_null = False

    for col, count in null_counts.items():

        if count > 0:

            has_null = True

            print(f"{col}: {count:,}건")

    if not has_null:
        print("결측치 없음")

    return {
        "filename": file_path.name,
        "rows": total_rows,
        "columns": columns,
        "missing_columns": missing_columns,
        "null_counts": null_counts,
        "region_counts": region_counts,
        "category_counts": category_counts,
        "subcategory_counts": subcategory_counts,
        "coordinate_missing": coordinate_missing,
        "has_coordinates": {
            "위도", "경도"
        }.issubset(columns)
    }


# ==================================================
# 6. 전국 데이터 수집 결과 집계
# ==================================================

def main():

    files = find_csv_files()

    total_rows = 0
    total_coordinate_missing = 0

    total_null_counts = Counter()
    total_region_counts = Counter()
    total_category_counts = Counter()
    total_subcategory_counts = Counter()

    column_sets = []
    success_files = []
    failed_files = []
    schema_issues = []

    for idx, file_path in enumerate(files, start=1):

        print("\n" + "=" * 60)

        print(
            f"[{idx}/{len(files)}] "
            "상가정보 데이터 확인"
        )

        print("=" * 60)

        try:

            result = inspect_file(file_path)

            total_rows += result["rows"]

            total_coordinate_missing += (
                result["coordinate_missing"]
            )

            total_null_counts.update(
                result["null_counts"]
            )

            total_region_counts.update(
                result["region_counts"]
            )

            total_category_counts.update(
                result["category_counts"]
            )

            total_subcategory_counts.update(
                result["subcategory_counts"]
            )

            column_sets.append(
                set(result["columns"])
            )

            if result["missing_columns"]:

                schema_issues.append({
                    "filename": file_path.name,
                    "missing_columns":
                        result["missing_columns"]
                })

            success_files.append(file_path.name)

        except Exception as e:

            print(f"\n파일 로딩 실패: {e}")

            failed_files.append({
                "filename": file_path.name,
                "error": str(e)
            })

    # --------------------------------------------------
    # 전국 데이터 수집 결과
    # --------------------------------------------------

    print("\n" + "=" * 60)
    print("[전국 상가정보 데이터 수집 결과]")
    print("=" * 60)

    print(f"전체 파일 수: {len(files)}개")

    print(
        f"정상 로딩 파일: "
        f"{len(success_files)}개"
    )

    print(
        f"로딩 실패 파일: "
        f"{len(failed_files)}개"
    )

    print(f"전체 데이터 수: {total_rows:,}건")

    valid_regions = [
        region for region in total_region_counts
        if region != "(결측)"
    ]

    print(f"확인된 시·도 명칭 수: {len(valid_regions)}개")

    if not success_files:
        print("정상적으로 로딩된 파일이 없습니다.")
        return

    # --------------------------------------------------
    # 지역별 데이터 분포
    # --------------------------------------------------

    print("\n[지역별 데이터 수]")

    for region, count in (
        total_region_counts.most_common()
    ):

        print(f"{region}: {count:,}건")

    # --------------------------------------------------
    # 업종 대분류별 데이터 분포
    # --------------------------------------------------

    print("\n[업종 대분류별 데이터 수]")

    for category, count in (
        total_category_counts.most_common()
    ):

        print(f"{category}: {count:,}건")

    # --------------------------------------------------
    # 업종 소분류별 데이터 분포
    # --------------------------------------------------

    print("\n[업종 소분류 상위 30개]")

    for category, count in (
        total_subcategory_counts.most_common(30)
    ):

        print(f"{category}: {count:,}건")

    # --------------------------------------------------
    # 전체 결측치 확인
    # --------------------------------------------------

    print("\n[전체 컬럼별 결측치]")

    for col, count in (
        total_null_counts.most_common()
    ):

        null_rate = (
            count / total_rows * 100
            if total_rows else 0
        )

        print(
            f"{col}: {count:,}건 "
            f"({null_rate:.2f}%)"
        )

    print("\n[좌표 결측치]")

    print(
        f"위도 또는 경도 누락: "
        f"{total_coordinate_missing:,}건"
    )

    # --------------------------------------------------
    # 지역별 파일 컬럼 일치 여부
    # --------------------------------------------------

    print("\n[파일별 컬럼 일치 여부]")

    if column_sets and all(
        cols == column_sets[0]
        for cols in column_sets
    ):

        print("정상 로딩 파일의 컬럼 구성 일치")

    else:

        print("파일별 컬럼 구성 차이 존재")

    if schema_issues:

        print("\n[핵심 컬럼 누락 파일]")

        for issue in schema_issues:

            print(issue["filename"])
            print(issue["missing_columns"])

        print(
            "주의: 컬럼 자체가 누락된 파일은 "
            "전체 결측치 집계에 별도 반영되지 않습니다."
        )

    # --------------------------------------------------
    # 서울 데이터 수 확인
    # --------------------------------------------------

    print("\n[서울특별시 데이터 수]")

    seoul_count = sum(
        count
        for region, count in total_region_counts.items()
        if region.strip() in ("서울특별시", "서울")
    )

    print(f"서울특별시: {seoul_count:,}건")

    # --------------------------------------------------
    # 실패 파일 확인
    # --------------------------------------------------

    if failed_files:

        print("\n[수집 검증 실패 파일]")

        for file in failed_files:

            print(file["filename"])
            print(file["error"])

    print("\n원본 파일 수정 및 전처리는 수행하지 않았습니다.")

    print("=" * 60)


if __name__ == "__main__":
    main()
