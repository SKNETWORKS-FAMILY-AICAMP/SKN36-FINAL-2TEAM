
import os
import time
import json
import requests

from pathlib import Path
from datetime import datetime
from dotenv import load_dotenv


# ==================================================
# 1. 환경변수 및 기본 설정
# ==================================================

load_dotenv()

API_KEY = os.getenv("TAGO_BUS_ROUTE_API_KEY")

if not API_KEY:
    raise ValueError("TAGO API 인증키가 설정되지 않았습니다.")

BASE_URL = (
    "https://apis.data.go.kr/1613000/"
    "BusRouteInfoInqireService"
)

# 프로젝트 최상위 경로
ROOT_DIR = Path(__file__).resolve().parents[2]

# 원본 데이터 저장 경로
RAW_DIR = (
    ROOT_DIR
    / "data"
    / "raw"
    / "D06_transport"
    / "bus_routes"
)

RAW_DIR.mkdir(parents=True, exist_ok=True)

# 테스트 모드
TEST_MODE = True
TEST_ROUTE_COUNT = 3

# 수집 대상 도시코드
TARGET_CITY_CODES = []

# 페이지당 조회 데이터 수
PAGE_SIZE = 100

# API 호출 간격 (초)
REQUEST_INTERVAL = 0.3

SESSION = requests.Session()


# ==================================================
# 2. 공통 API 호출 함수
# ==================================================

def request_api(endpoint, params=None):

    request_params = {
        "serviceKey": API_KEY,
        "_type": "json"
    }

    if params:
        request_params.update(params)

    time.sleep(REQUEST_INTERVAL)

    try:
        response = SESSION.get(
            f"{BASE_URL}/{endpoint}",
            params=request_params,
            timeout=30
        )

    except requests.RequestException:
        raise RuntimeError(
            f"{endpoint}: 네트워크 요청 실패"
        ) from None

    if response.status_code != 200:
        raise RuntimeError(
            f"{endpoint}: HTTP {response.status_code}"
        )

    try:
        data = response.json()

    except ValueError:
        raise RuntimeError(
            f"{endpoint}: JSON 응답 변환 실패"
        ) from None

    result = data.get("response", {})
    header = result.get("header", {})

    result_code = str(header.get("resultCode", ""))

    if result_code not in ("00", "0"):
        raise RuntimeError(
            f"API 오류: {result_code} / "
            f"{header.get('resultMsg')}"
        )

    return result.get("body") or {}


# ==================================================
# 3. 응답 데이터 추출
# ==================================================

def extract_items(body):

    items = body.get("items") or {}

    if not isinstance(items, dict):
        return []

    items = items.get("item") or []

    # 데이터가 1개인 경우
    if isinstance(items, dict):
        return [items]

    # 데이터가 여러 개인 경우
    if isinstance(items, list):
        return items

    return []


# ==================================================
# 4. 페이지네이션 처리
# ==================================================

def collect_all_pages(endpoint, params):

    records = []
    page_no = 1
    previous_items = None

    while True:

        request_params = {
            **params,
            "pageNo": page_no,
            "numOfRows": PAGE_SIZE
        }

        body = request_api(
            endpoint,
            request_params
        )

        items = extract_items(body)

        total_count = int(
            body.get("totalCount") or 0
        )

        if not items:

            if total_count > len(records):
                raise RuntimeError(
                    f"{endpoint}: 일부 페이지 누락"
                )

            break

        # 동일 페이지가 반복 반환되는 경우 방지
        if items == previous_items:
            raise RuntimeError(
                f"{endpoint}: 동일 페이지 반복"
            )

        records.extend(items)

        print(
            f"페이지 {page_no}: "
            f"{len(records):,}/{total_count:,}건"
        )

        if total_count and len(records) >= total_count:
            break

        if not total_count and len(items) < PAGE_SIZE:
            break

        previous_items = items
        page_no += 1

    return records


# ==================================================
# 5. 도시코드 목록 조회
# ==================================================

def get_city_codes():

    body = request_api("getCtyCodeList")

    return extract_items(body)


# ==================================================
# 6. 도시별 버스 노선 목록 조회
# ==================================================

def get_bus_routes(city_code):

    return collect_all_pages(
        "getRouteNoList",
        {
            "cityCode": city_code
        }
    )


# ==================================================
# 7. 버스 노선 상세정보 조회
# ==================================================

def get_route_detail(city_code, route_id):

    body = request_api(
        "getRouteInfoIem",
        {
            "cityCode": city_code,
            "routeId": route_id
        }
    )

    return extract_items(body)


# ==================================================
# 8. 노선별 경유 정류장 조회
# ==================================================

def get_route_stops(city_code, route_id):

    return collect_all_pages(
        "getRouteAcctoThrghSttnList",
        {
            "cityCode": city_code,
            "routeId": route_id
        }
    )


# ==================================================
# 9. JSON 파일 저장
# ==================================================

def save_json(records, filename, output_dir):

    output_dir.mkdir(parents=True, exist_ok=True)

    file_path = output_dir / f"{filename}.json"

    with open(
        file_path,
        "w",
        encoding="utf-8"
    ) as f:

        json.dump(
            records,
            f,
            ensure_ascii=False,
            indent=4
        )

    print(f"\n[저장 완료] {filename}.json")
    print(f"전체 데이터 수: {len(records):,}건")
    print(f"저장 경로: {file_path}")


# ==================================================
# 10. 전체 데이터 수집
# ==================================================

def main():

    collected_at = (
        datetime.now().astimezone().isoformat()
    )

    timestamp = datetime.now().strftime(
        "%Y%m%d_%H%M%S"
    )

    # 테스트 데이터와 실제 수집 데이터 분리
    folder_name = (
        f"test_{timestamp}"
        if TEST_MODE
        else f"full_{timestamp}"
    )

    output_dir = RAW_DIR / folder_name

    # --------------------------------------------------
    # 1) 도시코드 목록 조회
    # --------------------------------------------------

    print("\n[1. 도시코드 목록 조회]")

    cities = get_city_codes()

    if not cities:
        raise RuntimeError(
            "도시코드 조회 결과가 없습니다."
        )

    for city in cities:

        print(
            f"{city.get('citycode')} : "
            f"{city.get('cityname')}"
        )

    save_json(
        cities,
        "city_codes",
        output_dir
    )

    # --------------------------------------------------
    # 2) 수집 대상 도시 선택
    # --------------------------------------------------

    if TARGET_CITY_CODES:

        target_codes = {
            str(code) for code in TARGET_CITY_CODES
        }

        selected_cities = [
            city for city in cities
            if str(city["citycode"]) in target_codes
        ]

        found_codes = {
            str(city["citycode"])
            for city in selected_cities
        }

        if target_codes - found_codes:
            raise ValueError(
                f"지원하지 않는 도시코드: "
                f"{target_codes - found_codes}"
            )

    elif TEST_MODE:

        city_code = input(
            "\n테스트할 도시코드 입력: "
        ).strip()

        selected_cities = [
            city for city in cities
            if str(city["citycode"]) == city_code
        ]

    else:

        raise ValueError(
            "TARGET_CITY_CODES를 먼저 설정해주세요."
        )

    if not selected_cities:
        raise ValueError(
            "유효한 대상 도시가 없습니다."
        )

    all_routes = []
    all_route_details = []
    all_route_stops = []
    failed_routes = []

    # --------------------------------------------------
    # 3) 도시별 버스 노선 수집
    # --------------------------------------------------

    try:

        for city in selected_cities:

            city_code = str(city["citycode"])
            city_name = city["cityname"]

            print(
                f"\n[2. {city_name} 버스 노선 조회]"
            )

            routes = get_bus_routes(city_code)

            print(f"전체 노선 수: {len(routes):,}")

            # 테스트 모드: 처음 3개 노선만 수집
            if TEST_MODE:
                routes = routes[:TEST_ROUTE_COUNT]

            print(
                f"수집 대상 노선 수: {len(routes):,}"
            )

            for idx, route in enumerate(
                routes, start=1
            ):

                route_id = route.get("routeid")
                route_no = route.get("routeno")

                if not route_id:

                    failed_routes.append({
                        "city_code": city_code,
                        "route_no": route_no,
                        "error": "노선 ID 없음"
                    })

                    continue

                metadata = {
                    "city_code": city_code,
                    "city_name": city_name,
                    "route_id": route_id,
                    "route_no": route_no,
                    "collected_at": collected_at
                }

                print(
                    f"\n[{idx}/{len(routes)}] "
                    f"{city_name} / "
                    f"{route_no}번 / {route_id}"
                )

                all_routes.append({
                    **route,
                    **metadata
                })

                # 노선 상세정보 수집
                try:

                    details = get_route_detail(
                        city_code,
                        route_id
                    )

                    if not details:
                        raise RuntimeError(
                            "노선 상세정보 없음"
                        )

                    for detail in details:

                        all_route_details.append({
                            **detail,
                            **metadata
                        })

                    print(
                        f"상세정보: {len(details)}건"
                    )

                except RuntimeError as e:

                    print(f"상세정보 수집 실패: {e}")

                    failed_routes.append({
                        **metadata,
                        "endpoint": "getRouteInfoIem",
                        "error": str(e)
                    })

                # 노선별 경유 정류장 수집
                try:

                    stops = get_route_stops(
                        city_code,
                        route_id
                    )

                    if not stops:
                        raise RuntimeError(
                            "경유 정류장 없음"
                        )

                    for stop in stops:

                        all_route_stops.append({
                            **stop,
                            **metadata
                        })

                    print(
                        f"경유 정류장: {len(stops)}건"
                    )

                except RuntimeError as e:

                    print(f"경유 정류장 수집 실패: {e}")

                    failed_routes.append({
                        **metadata,
                        "endpoint":
                            "getRouteAcctoThrghSttnList",
                        "error": str(e)
                    })

    # --------------------------------------------------
    # 4) 수집 결과 JSON 저장
    # 중간에 실행이 중단되어도 확보한 데이터 저장
    # --------------------------------------------------

    finally:

        save_json(
            all_routes,
            "bus_routes",
            output_dir
        )

        save_json(
            all_route_details,
            "bus_route_details",
            output_dir
        )

        save_json(
            all_route_stops,
            "bus_route_stops",
            output_dir
        )

        save_json(
            failed_routes,
            "failed_routes",
            output_dir
        )

        print("\n========== 수집 결과 ==========")

        print(
            f"수집 대상 도시: "
            f"{len(selected_cities)}개"
        )

        print(f"버스 노선: {len(all_routes):,}건")

        print(
            f"노선 상세정보: "
            f"{len(all_route_details):,}건"
        )

        print(
            f"경유 정류장: "
            f"{len(all_route_stops):,}건"
        )

        print(f"수집 실패: {len(failed_routes):,}건")

        if TEST_MODE:
            print("\n현재 테스트 모드입니다.")

        print("===============================")


if __name__ == "__main__":
    main()
