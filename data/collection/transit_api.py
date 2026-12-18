
import os
import json
import requests

from datetime import datetime, timezone, timedelta
from dotenv import load_dotenv
from geocoding import get_coordinates


# 1. 환경변수 및 API 키 설정
load_dotenv()

API_KEY = os.getenv("KAKAO_REST_API_KEY")

if not API_KEY:
    raise ValueError("REST API 키가 설정되지 않았습니다.")

HEADERS = {
    "Authorization": f"KakaoAK {API_KEY}"
}

TRANSIT_API_URL = (
    "https://dapi.kakao.com/v2/routing/publictraffic"
)

KST = timezone(timedelta(hours=9))


# 2. 대중교통 경로 조회
def get_transit_routes(start, end):

    params = {
        "start_x": start["longitude"],
        "start_y": start["latitude"],
        "end_x": end["longitude"],
        "end_y": end["latitude"],
        "s_name": start["name"],
        "e_name": end["name"],
        "input_coord": "WGS84",
        "output_coord": "WGS84"
    }

    requested_at = datetime.now(KST).isoformat()

    response = requests.get(
        TRANSIT_API_URL,
        headers=HEADERS,
        params=params,
        timeout=30
    )

    # HTTP 오류 확인
    if response.status_code != 200:
        print("Status Code:", response.status_code)
        print("Response:", response.text)

    response.raise_for_status()

    data = response.json()

    # 경로 조회 성공 여부 확인
    if data.get("status") != "OK":
        raise ValueError(
            f"경로 조회 실패: {data.get('status')}"
        )

    return {
        "requested_at": requested_at,
        "start": start,
        "end": end,
        "data": data
    }


# 3. 주요 통근 데이터 추출
def extract_route_data(result):

    routes = result["data"].get("routes", [])
    records = []

    for idx, route in enumerate(routes, start=1):

        prop = route["properties"]
        fare = prop.get("fare") or {}

        records.append({
            "route_id": idx,

            # D05-02: 통근 소요 시간
            "total_time_sec": prop.get("totalTime"),

            # D05-03: 환승 횟수
            "transfer_count": prop.get("transfers"),

            # D05-04: 편도 교통 요금
            "oneway_fare": fare.get("value"),

            # D05-05: 이동수단 및 조회 시각
            "transport_type": prop.get("type"),
            "requested_at": result["requested_at"],

            # 추가 데이터: 이동 거리
            "total_distance_m": prop.get("totalDistance")
        })

    return records


# 4. API 호출 테스트
if __name__ == "__main__":

    start_query = input("출발지 입력: ").strip()
    end_query = input("도착지 입력: ").strip()

    # 출발지 및 도착지 좌표 조회
    start = get_coordinates(start_query)
    end = get_coordinates(end_query)

    print("\n[출발지]")
    print(start)

    print("\n[도착지]")
    print(end)

    # 대중교통 경로 API 호출
    result = get_transit_routes(start, end)

    # 주요 데이터 추출
    records = extract_route_data(result)

    print("\n[전체 경로 수]")
    print(len(records))

    print("\n[통근 경로 조회 결과]")
    print(
        json.dumps(
            records,
            ensure_ascii=False,
            indent=4
        )
    )

    # 원본 API 응답 확인 (필요 시 주석 해제)
    # print(json.dumps(
    #     result["data"],
    #     ensure_ascii=False,
    #     indent=4
    # ))
