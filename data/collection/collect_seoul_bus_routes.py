
from pathlib import Path

import pandas as pd


# ==================================================
# 1. 데이터 경로 설정
# ==================================================

ROOT_DIR = Path(__file__).resolve().parents[2]

RAW_DIR = (
    ROOT_DIR
    / "data"
    / "raw"
    / "D06_transport"
    / "bus_routes"
    / "seoul"
)


# ==================================================
# 2. 서울시 버스 노선 데이터 불러오기
# ==================================================

def load_seoul_bus_routes():

    files = sorted(
        file for file in RAW_DIR.glob("*.xlsx")
        if not file.name.startswith("~$")
    )

    if not files:
        raise FileNotFoundError(
            "서울시 버스 노선 XLSX 파일이 없습니다."
        )

    if len(files) > 1:
        raise ValueError(
            "원본 XLSX 파일을 하나만 넣어주세요."
        )

    file_path = files[0]

    df = pd.read_excel(
        file_path,
        engine="openpyxl",
        dtype=str
    )

    print(f"파일명: {file_path.name}")
    print("파일 형식: XLSX")

    return df


# ==================================================
# 3. 데이터 수집 결과 확인
# ==================================================

def inspect_data(df):

    print("\n[데이터 크기]")
    print(f"전체 행 수: {len(df):,}")
    print(f"전체 컬럼 수: {len(df.columns)}")

    print("\n[컬럼 목록]")
    print(df.columns.tolist())

    print("\n[데이터 미리보기]")
    print(df.head().to_string(index=False))

    print("\n[컬럼별 결측치]")
    print(df.isnull().sum())

    print("\n[고유 버스 노선 수]")

    if "ROUTE_ID" in df.columns:
        print(f"{df['ROUTE_ID'].nunique():,}개")

    print("\n[고유 버스 정류장 수]")

    if "NODE_ID" in df.columns:
        print(f"{df['NODE_ID'].nunique():,}개")

    print("\n[완전히 중복된 행 수]")
    print(df.duplicated().sum())


# ==================================================
# 4. 실행
# ==================================================

if __name__ == "__main__":

    df = load_seoul_bus_routes()

    inspect_data(df)
