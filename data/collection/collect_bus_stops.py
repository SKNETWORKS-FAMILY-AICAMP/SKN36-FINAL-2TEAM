
from pathlib import Path

import pandas as pd


# 프로젝트 최상위 경로
ROOT_DIR = Path(__file__).resolve().parents[2]

# 버스정류장 원본 데이터 경로
RAW_DIR = (
    ROOT_DIR
    / "data"
    / "raw"
    / "D06_transport"
    / "bus_stops"
)


# 1. 원본 CSV 파일 불러오기
def load_bus_stops():

    csv_files = sorted(RAW_DIR.glob("*.csv"))

    if not csv_files:
        raise FileNotFoundError(
            "버스정류장 CSV 파일이 없습니다."
        )

    if len(csv_files) > 1:
        raise ValueError(
            "원본 CSV 파일을 하나만 넣어주세요."
        )

    file_path = csv_files[0]

    # 한글 인코딩 대응
    for encoding in ["utf-8-sig", "cp949", "euc-kr"]:
        try:
            df = pd.read_csv(
                file_path,
                encoding=encoding,
                dtype=str
            )

            print(f"파일명: {file_path.name}")
            print(f"인코딩: {encoding}")

            return df

        except UnicodeDecodeError:
            continue

    raise ValueError("CSV 인코딩 확인 필요")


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

    df = load_bus_stops()

    inspect_data(df)
