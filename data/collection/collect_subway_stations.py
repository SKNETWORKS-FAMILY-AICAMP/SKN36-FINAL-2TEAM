
from pathlib import Path

import pandas as pd


# 프로젝트 최상위 경로
ROOT_DIR = Path(__file__).resolve().parents[2]

# 도시철도역 원본 데이터 경로
RAW_DIR = (
    ROOT_DIR
    / "data"
    / "raw"
    / "D06_transport"
    / "subway_stations"
)


# 1. 원본 데이터 불러오기
def load_subway_stations():

    files = sorted(
        list(RAW_DIR.glob("*.csv"))
        + list(RAW_DIR.glob("*.xlsx"))
    )

    if not files:
        raise FileNotFoundError(
            "도시철도역 원본 파일이 없습니다."
        )

    if len(files) > 1:
        raise ValueError(
            "원본 파일을 하나만 넣어주세요."
        )

    file_path = files[0]

    print(f"파일명: {file_path.name}")

    # XLSX 파일 읽기
    if file_path.suffix.lower() == ".xlsx":

        df = pd.read_excel(
            file_path,
            engine="openpyxl",
            dtype=str
        )

        print("파일 형식: XLSX")

        return df

    # CSV 파일 읽기
    for encoding in ["utf-8-sig", "cp949", "euc-kr"]:

        try:

            df = pd.read_csv(
                file_path,
                encoding=encoding,
                dtype=str
            )

            print("파일 형식: CSV")
            print(f"인코딩: {encoding}")

            return df

        except UnicodeDecodeError:
            continue

    raise ValueError("파일 인코딩 확인 필요")


# 2. 데이터 수집 결과 확인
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


# 3. 실행
if __name__ == "__main__":

    df = load_subway_stations()

    inspect_data(df)
