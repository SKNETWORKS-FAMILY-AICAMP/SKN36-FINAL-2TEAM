
from pathlib import Path

import pandas as pd


# ==================================================
# 1. 기본 설정
# ==================================================

ROOT_DIR = Path(__file__).resolve().parents[2]

RAW_DIR = (
    ROOT_DIR
    / "data"
    / "raw"
    / "D07_infrastructure"
)

# 실제 원본 데이터의 서울 시도코드
SEOUL_CODE = "110000"

REQUIRED_COLUMNS = [
    "암호화요양기호",
    "요양기관명",
    "종별코드",
    "종별코드명",
    "시도코드",
    "시도코드명",
    "시군구코드",
    "시군구코드명",
    "주소",
    "좌표(X)",
    "좌표(Y)"
]


# ==================================================
# 2. CSV 파일 불러오기
# ==================================================

def load_medical_data(folder_name):

    folder_path = RAW_DIR / folder_name

    files = sorted(folder_path.glob("*.csv"))

    if not files:
        raise FileNotFoundError(
            f"CSV 파일이 없습니다: {folder_path}"
        )

    if len(files) > 1:
        raise ValueError(
            f"원본 CSV 파일을 하나만 넣어주세요: {folder_path}"
        )

    file_path = files[0]

    for encoding in ["utf-8-sig", "cp949", "euc-kr"]:

        try:

            df = pd.read_csv(
                file_path,
                encoding=encoding,
                dtype=str
            )

            print(f"\n파일명: {file_path.name}")
            print(f"인코딩: {encoding}")

            return df

        except UnicodeDecodeError:
            continue

    raise ValueError("CSV 인코딩 확인 필요")


# ==================================================
# 3. 데이터 컬럼 검증
# ==================================================

def validate_columns(df):

    missing_columns = [
        col for col in REQUIRED_COLUMNS
        if col not in df.columns
    ]

    if missing_columns:

        raise ValueError(
            f"필수 컬럼 누락: {missing_columns}"
        )

    print("필수 컬럼 검증: 정상")


# ==================================================
# 4. 서울시 데이터 추출
# ==================================================

def filter_seoul(df):

    seoul_df = df[
        df["시도코드"].str.strip() == SEOUL_CODE
    ].copy()

    return seoul_df


# ==================================================
# 5. 좌표 품질 검사
# ==================================================

def inspect_coordinates(df, is_seoul=False):

    # 숫자 변환
    longitude = pd.to_numeric(
        df["좌표(X)"],
        errors="coerce"
    )

    latitude = pd.to_numeric(
        df["좌표(Y)"],
        errors="coerce"
    )

    # 좌표 결측 행
    missing_mask = (
        df["좌표(X)"].isna()
        | df["좌표(Y)"].isna()
    )

    # 숫자 변환 실패
    non_numeric_mask = (
        (longitude.isna() & df["좌표(X)"].notna())
        | (latitude.isna() & df["좌표(Y)"].notna())
    )

    # 숫자로 정상 변환된 좌표
    valid_mask = (
        longitude.notna()
        & latitude.notna()
    )

    # 서울 / 전국 좌표 범위 설정
    if is_seoul:

        lon_min, lon_max = 126.7, 127.3
        lat_min, lat_max = 37.4, 37.8

    else:

        lon_min, lon_max = 124, 132
        lat_min, lat_max = 33, 39

    # 좌표 범위 이상치
    outlier_mask = (
        valid_mask
        & ~(
            longitude.between(lon_min, lon_max)
            & latitude.between(lat_min, lat_max)
        )
    )

    print("\n[좌표 품질 검사]")

    print(
        f"좌표 결측 행: "
        f"{missing_mask.sum():,}건"
    )

    print(
        f"좌표 숫자 변환 실패: "
        f"{non_numeric_mask.sum():,}건"
    )

    print(
        f"좌표 범위 이상치: "
        f"{outlier_mask.sum():,}건"
    )

    print("\n[좌표 범위]")

    print(f"최소 경도: {longitude.min()}")
    print(f"최대 경도: {longitude.max()}")
    print(f"최소 위도: {latitude.min()}")
    print(f"최대 위도: {latitude.max()}")

    # 이상치 데이터 확인
    if outlier_mask.any():

        print("\n[좌표 이상치 미리보기]")

        print(
            df.loc[
                outlier_mask,
                [
                    "요양기관명",
                    "주소",
                    "좌표(X)",
                    "좌표(Y)"
                ]
            ].head(10).to_string(index=False)
        )


# ==================================================
# 6. 전체 데이터 품질 검사
# ==================================================

def inspect_quality(df, title, is_seoul=False):

    print("\n" + "=" * 60)
    print(f"[{title}]")
    print("=" * 60)

    print(f"전체 데이터 수: {len(df):,}건")
    print(f"전체 컬럼 수: {len(df.columns)}개")

    # 컬럼 확인
    print("\n[컬럼 목록]")
    print(df.columns.tolist())

    validate_columns(df)

    # 데이터 미리보기
    print("\n[데이터 미리보기]")

    preview_columns = [
        "요양기관명",
        "종별코드명",
        "시도코드명",
        "시군구코드명",
        "좌표(X)",
        "좌표(Y)"
    ]

    print(
        df[preview_columns]
        .head()
        .to_string(index=False)
    )

    # 전체 컬럼 결측치 검사
    print("\n[전체 컬럼별 결측치]")

    null_counts = df.isnull().sum()

    for column, count in null_counts.items():

        rate = (
            count / len(df) * 100
            if len(df) else 0
        )

        print(
            f"{column}: "
            f"{count:,}건 ({rate:.2f}%)"
        )

    # 필수 컬럼 결측치 검사
    print("\n[필수 컬럼 결측치]")

    print(
        df[REQUIRED_COLUMNS]
        .isnull()
        .sum()
        .to_string()
    )

    # 중복 데이터 검사
    duplicate_rows = df.duplicated().sum()

    duplicate_ids = (
        df["암호화요양기호"]
        .dropna()
        .duplicated()
        .sum()
    )

    print("\n[중복 데이터 검사]")

    print(
        f"완전히 중복된 행: "
        f"{duplicate_rows:,}건"
    )

    print(
        f"중복 시설 ID: "
        f"{duplicate_ids:,}건"
    )

    print(
        f"고유 시설 ID: "
        f"{df['암호화요양기호'].nunique():,}개"
    )

    # 좌표 품질 검사
    inspect_coordinates(df, is_seoul)

    # 의료시설 유형별 집계
    print("\n[시설 유형별 데이터 수]")

    print(
        df["종별코드명"]
        .value_counts(dropna=False)
        .to_string()
    )


# ==================================================
# 7. 지역별 데이터 집계
# ==================================================

def inspect_regions(df, seoul_df):

    print("\n[전국 시·도별 데이터 수]")

    print(
        df["시도코드명"]
        .value_counts()
        .to_string()
    )

    print("\n[서울시 자치구별 데이터 수]")

    print(
        seoul_df["시군구코드명"]
        .value_counts()
        .to_string()
    )

    district_count = (
        seoul_df["시군구코드명"].nunique()
    )

    print(
        f"\n확인된 서울 자치구: "
        f"{district_count}/25개"
    )


# ==================================================
# 8. 전국 및 서울 데이터 종합 검사
# ==================================================

def run_inspection(folder_name, facility_name):

    # 원본 데이터 로딩
    df = load_medical_data(folder_name)

    validate_columns(df)

    # 서울시 데이터 추출
    seoul_df = filter_seoul(df)

    # 전국 데이터 품질 검사
    inspect_quality(
        df,
        f"전국 {facility_name} 데이터 품질 검사"
    )

    # 서울시 데이터 품질 검사
    inspect_quality(
        seoul_df,
        f"서울시 {facility_name} 데이터 품질 검사",
        is_seoul=True
    )

    # 지역별 데이터 확인
    inspect_regions(df, seoul_df)

    # 최종 결과
    seoul_rate = (
        len(seoul_df) / len(df) * 100
        if len(df) else 0
    )

    print("\n" + "=" * 60)
    print(f"[{facility_name} 최종 수집 결과]")
    print("=" * 60)

    print(f"전국 데이터: {len(df):,}건")
    print(f"서울 데이터: {len(seoul_df):,}건")
    print(f"서울 비율: {seoul_rate:.2f}%")

    print("\n원본 파일은 수정하지 않았습니다.")

    return df, seoul_df
