
import os
import json
import time
import requests
import xml.etree.ElementTree as ET

from pathlib import Path
from datetime import datetime
from dotenv import load_dotenv


# ==================================================
# 1. 환경변수 및 기본 설정
# ==================================================

load_dotenv()

API_KEY = os.getenv("CULTURE_API_KEY")
API_URL = os.getenv("CULTURE_API_URL")

if not API_KEY or not API_URL:
    raise ValueError(
        "CULTURE_API_KEY 또는 "
        "CULTURE_API_URL을 확인해주세요."
    )

API_URL = API_URL.rstrip("/")

ROOT_DIR = Path(__file__).resolve().parents[2]

RAW_DIR = (
    ROOT_DIR
    / "data"
    / "raw"
    / "D07_infrastructure"
    / "culture"
)

RAW_DIR.mkdir(parents=True, exist_ok=True)

# 테스트 모드
TEST_MODE = False

PAGE_SIZE = 10 if TEST_MODE else 100

MAX_PAGES = 1000
MAX_RETRIES = 5
REQUEST_INTERVAL = 0.3

SESSION = requests.Session()

# 시설별 API Endpoint
FACILITY_TYPES = {
    "performingplace": "공연장",
    "artgallery": "미술관",
    "museum": "박물관",
    "hall": "문화복지회관",
    "library": "도서관"
}


# ==================================================
# 2. JSON 파일 저장
# ==================================================

def save_json(data, file_path):

    file_path.parent.mkdir(
        parents=True,
        exist_ok=True
    )

    temp_path = file_path.with_suffix(".tmp")

    with open(
        temp_path,
        "w",
        encoding="utf-8"
    ) as f:

        json.dump(
            data,
            f,
            ensure_ascii=False,
            indent=2
        )

    temp_path.replace(file_path)

    print(f"저장 완료: {file_path}")


# ==================================================
# 3. XML 데이터를 Python 객체로 변환
# ==================================================

def xml_to_dict(element):

    children = list(element)

    if not children:
        return element.text

    result = {}

    for child in children:

        key = child.tag.split("}")[-1]

        value = xml_to_dict(child)

        if key not in result:

            result[key] = value

        elif isinstance(result[key], list):

            result[key].append(value)

        else:

            result[key] = [
                result[key],
                value
            ]

    return result


# ==================================================
# 4. XML 응답 처리
# ==================================================

def parse_response(content):

    try:

        root = ET.fromstring(content)

    except ET.ParseError:

        raise RuntimeError(
            "XML 응답 변환 실패"
        ) from None

    # XML namespace 제거
    for element in root.iter():

        element.tag = element.tag.split("}")[-1]

    # API 결과 코드 확인
    result_code = (
        root.findtext(".//resultCode")
        or root.findtext(".//returnReasonCode")
    )

    result_message = (
        root.findtext(".//resultMsg")
        or root.findtext(".//returnAuthMsg")
        or root.findtext(".//errMsg")
    )

    if result_code is not None:

        if result_code.strip() not in (
            "00", "0", "0000"
        ):

            raise RuntimeError(
                f"API 오류: "
                f"{result_code} / {result_message}"
            )

    body = root.find(".//body")

    if body is None:

        raise RuntimeError(
            "XML 응답에 body가 없습니다."
        )

    # 전체 데이터 건수
    total_text = body.findtext("totalCount")

    if total_text is None:

        total_text = body.findtext(
            ".//totalCount"
        )

    if total_text is None:

        raise RuntimeError(
            "totalCount 필드를 "
            "찾을 수 없습니다."
        )

    total_count = int(total_text.strip())

    # 실제 시설 데이터 추출
    item_elements = body.findall(".//item")

    # 문화포털 응답의 대안 구조 대응
    if not item_elements:

        item_elements = body.findall(".//perforList")

    if not item_elements:

        # seq와 culName을 가진 시설 레코드 탐색
        item_elements = [
            element
            for element in body.iter()
            if (
                element.find("seq") is not None
                and element.find("culName") is not None
            )
        ]

    items = [
        xml_to_dict(element)
        for element in item_elements
    ]

    if not all(
        isinstance(item, dict)
        for item in items
    ):

        raise RuntimeError(
            "시설 레코드 형식 확인 필요"
        )

    return {
        "total_count": total_count,
        "items": items
    }


# ==================================================
# 5. API 호출 및 자동 재시도
# ==================================================

def request_api(endpoint, page_no):

    url = f"{API_URL}/{endpoint}"

    # 공식 API 명세의 대소문자 유지
    params = {
        "serviceKey": API_KEY,
        "PageNo": page_no,
        "numOfrows": PAGE_SIZE
    }

    for attempt in range(1, MAX_RETRIES + 1):

        time.sleep(REQUEST_INTERVAL)

        try:

            response = SESSION.get(
                url,
                params=params,
                timeout=(15, 60)
            )

        except requests.RequestException as e:

            print(
                f"네트워크 오류: "
                f"{type(e).__name__}"
            )

        else:

            if response.status_code == 200:

                if page_no == 1:

                    print("\n[XML 원본 응답 미리보기]")

                    print(
                        response.text.replace(
                            API_KEY, "***"
                        )[:1500]
                    )

                return parse_response(
                    response.content
                )

            elif response.status_code in (
                400, 401, 403, 404, 429
            ):

                raise RuntimeError(
                    f"HTTP 오류: "
                    f"{response.status_code}\n"
                    + response.text.replace(
                        API_KEY, "***"
                    )[:500]
                )

            else:

                print(
                    f"서버 오류: "
                    f"{response.status_code}"
                )

        if attempt < MAX_RETRIES:

            wait_seconds = (
                5 * (2 ** (attempt - 1))
            )

            print(
                f"{wait_seconds}초 후 재시도"
            )

            time.sleep(wait_seconds)

    raise RuntimeError(
        f"{endpoint} 페이지 {page_no}: "
        f"API 호출 실패"
    )


# ==================================================
# 6. 시설 유형별 전국 데이터 수집
# ==================================================

def collect_facilities(
    endpoint,
    records,
    stats
):

    previous_items = None

    for page_no in range(1, MAX_PAGES + 1):

        response = request_api(
            endpoint,
            page_no
        )

        items = response["items"]

        total_count = response["total_count"]

        if stats["api_total_count"] is None:

            stats["api_total_count"] = (
                total_count
            )

        elif (
            total_count
            != stats["api_total_count"]
        ):

            raise RuntimeError(
                "수집 중 API 전체 건수가 "
                "변경되었습니다."
            )

        if not items:

            if len(records) == total_count:

                stats["complete"] = True

                break

            raise RuntimeError(
                "전체 수집 완료 전 빈 페이지 반환"
            )

        if items == previous_items:

            raise RuntimeError(
                "동일 페이지 반복 반환"
            )

        if len(records) + len(items) > total_count:

            raise RuntimeError(
                "API 전체 데이터 건수 초과"
            )

        records.extend(items)

        stats["pages_collected"] = page_no

        progress = (
            len(records) / total_count * 100
            if total_count else 100
        )

        print(
            f"{FACILITY_TYPES[endpoint]} | "
            f"페이지 {page_no} | "
            f"{len(records):,}/"
            f"{total_count:,}건 | "
            f"{progress:.2f}%"
        )

        if len(records) == total_count:

            stats["complete"] = True

            break

        if TEST_MODE:
            break

        previous_items = items


# ==================================================
# 7. 데이터 품질 검사
# ==================================================

def inspect_quality(records):
    import pandas as pd

    if not records:
        return {}

    df = pd.DataFrame(records)

    # 원본 records는 변경하지 않음
    df = df.replace(
        r"^\s*$",
        pd.NA,
        regex=True
    )

    print("\n[데이터 품질 검사]")

    print(f"전체 행 수: {len(df):,}건")

    print(
        f"전체 컬럼 수: "
        f"{len(df.columns)}개"
    )

    print("\n[컬럼 목록]")
    print(df.columns.tolist())

    print("\n[데이터 미리보기]")
    print(df.head(3).to_string(index=False))

    # --------------------------------------------------
    # 결측치 및 중복 검사
    # --------------------------------------------------

    null_counts = df.isna().sum()

    # 중첩 XML 구조까지 대응하는 중복 검사
    serialized = [
        json.dumps(
            item,
            ensure_ascii=False,
            sort_keys=True
        )
        for item in records
    ]

    duplicate_rows = (
        len(serialized)
        - len(set(serialized))
    )

    print("\n[컬럼별 결측치]")
    print(null_counts.to_string())

    print(f"\n완전히 중복된 행: {duplicate_rows:,}건")

    summary = {
        "total_rows": len(df),
        "total_columns": len(df.columns),
        "columns": df.columns.tolist(),
        "duplicate_rows": duplicate_rows,
        "null_counts": {
            col: int(count)
            for col, count in null_counts.items()
        }
    }

    # --------------------------------------------------
    # 필수 컬럼 검사
    # --------------------------------------------------

    required_columns = [
        "seq",
        "culName",
        "culGrpName",
        "gpsX",
        "gpsY"
    ]

    missing_columns = [
        col
        for col in required_columns
        if col not in df.columns
    ]

    summary["missing_columns"] = (
        missing_columns
    )

    print("\n[필수 컬럼 누락]")
    print(missing_columns)

    # --------------------------------------------------
    # 시설 일련번호 중복 검사
    # --------------------------------------------------

    if "seq" in df.columns:

        duplicate_ids = int(
            df["seq"].dropna().duplicated().sum()
        )

        summary["duplicate_ids"] = duplicate_ids

        print(
            f"\n시설 일련번호 중복: "
            f"{duplicate_ids:,}건"
        )

    # --------------------------------------------------
    # 시설 유형 확인
    # --------------------------------------------------

    if "culGrpName" in df.columns:

        print("\n[시설 유형별 데이터 수]")

        type_counts = (
            df["culGrpName"]
            .value_counts(dropna=False)
        )

        print(type_counts.to_string())

    # --------------------------------------------------
    # 좌표 품질 검사
    # --------------------------------------------------

    if {
        "gpsX",
        "gpsY"
    }.issubset(df.columns):

        longitude = pd.to_numeric(
            df["gpsX"],
            errors="coerce"
        )

        latitude = pd.to_numeric(
            df["gpsY"],
            errors="coerce"
        )

        missing_mask = (
            df["gpsX"].isna()
            | df["gpsY"].isna()
        )

        non_numeric_mask = (
            (
                longitude.isna()
                & df["gpsX"].notna()
            )
            | (
                latitude.isna()
                & df["gpsY"].notna()
            )
        )

        numeric_mask = (
            longitude.notna()
            & latitude.notna()
        )

        # 대한민국 대략적인 경위도 범위
        outlier_mask = (
            numeric_mask
            & ~(
                longitude.between(124, 132)
                & latitude.between(33, 39)
            )
        )

        # 서울·경기·인천을 포함하는 대략적인 범위
        capital_bbox_mask = (
            longitude.between(124.5, 128)
            & latitude.between(36.8, 38.4)
        )

        coordinate_summary = {
            "coordinate_missing": int(
                missing_mask.sum()
            ),
            "coordinate_non_numeric": int(
                non_numeric_mask.sum()
            ),
            "coordinate_outlier": int(
                outlier_mask.sum()
            ),
            "capital_bbox_candidate_count": int(
                capital_bbox_mask.sum()
            )
        }

        print("\n[좌표 품질 검사]")

        for name, count in (
            coordinate_summary.items()
        ):

            print(f"{name}: {count:,}건")

        summary.update(coordinate_summary)

        print("\n[좌표 범위]")

        print(f"최소 경도: {longitude.min()}")
        print(f"최대 경도: {longitude.max()}")
        print(f"최소 위도: {latitude.min()}")
        print(f"최대 위도: {latitude.max()}")

    else:

        summary["coordinate_check"] = (
            "좌표 컬럼 확인 필요"
        )

    return summary


# ==================================================
# 8. 전체 실행
# ==================================================

def main():

    timestamp = datetime.now().strftime(
        "%Y%m%d_%H%M%S"
    )

    folder_name = (
        f"test_{timestamp}"
        if TEST_MODE
        else timestamp
    )

    output_dir = RAW_DIR / folder_name

    output_dir.mkdir(
        parents=True,
        exist_ok=True
    )

    all_summary = {}

    total_records = 0

    interrupted = False

    print("=" * 60)
    print("[전국 문화시설 데이터 수집 시작]")
    print("=" * 60)

    try:

        for endpoint, facility_name in (
            FACILITY_TYPES.items()
        ):

            print("\n" + "=" * 60)

            print(
                f"[{facility_name} 수집 시작]"
            )

            print("=" * 60)

            records = []

            stats = {
                "api_total_count": None,
                "pages_collected": 0,
                "complete": False
            }

            error = None

            try:

                collect_facilities(
                    endpoint,
                    records,
                    stats
                )

            except KeyboardInterrupt:

                interrupted = True

                error = "사용자에 의해 수집 중단"

            except Exception as e:

                error = str(e).replace(
                    API_KEY,
                    "***"
                )

                print(f"\n수집 오류: {error}")

            finally:

                if records:

                    save_json(
                        records,
                        output_dir / f"{endpoint}.json"
                    )

                    try:

                        quality = inspect_quality(
                            records
                        )

                    except Exception as e:

                        quality = {
                            "inspection_error": str(e)
                        }

                else:

                    quality = {}

                total_records += len(records)

                all_summary[endpoint] = {
                    "facility_type": facility_name,
                    "endpoint": (
                        f"{API_URL}/{endpoint}"
                    ),
                    **stats,
                    "collected_count": len(records),
                    "error": error,
                    "quality": quality
                }

            if interrupted:
                break

    finally:

        # 전체 시설 수집 여부 확인
        complete = (
            len(all_summary) == len(FACILITY_TYPES)
            and all(
                result["complete"]
                for result in all_summary.values()
            )
        )

        summary = {
            "dataset_name": "전국 문화시설 정보",
            "provider": "한국문화정보원",
            "source_id": "15138930",
            "source_url": (
                "https://www.data.go.kr/"
                "data/15138930/openapi.do"
            ),
            "scope": "전국",
            "collected_at": (
                datetime.now()
                .astimezone()
                .isoformat()
            ),
            "test_mode": TEST_MODE,
            "total_records": total_records,
            "complete": complete,
            "facilities": all_summary,
            "preprocessed": False
        }

        save_json(
            summary,
            output_dir / "collection_summary.json"
        )

        print("\n" + "=" * 60)
        print("[최종 수집 결과]")
        print("=" * 60)

        for endpoint, result in (
            all_summary.items()
        ):

            print(
                f"{result['facility_type']}: "
                f"{result['collected_count']:,}건 | "
                f"완료: {result['complete']}"
            )

        print(
            f"\n전체 수집 데이터: "
            f"{total_records:,}건"
        )

        print(f"전체 수집 완료: {complete}")

        print(f"저장 경로: {output_dir}")

        SESSION.close()


if __name__ == "__main__":
    main()
