
import os
import requests
import pandas as pd

from dotenv import load_dotenv

load_dotenv()

API_KEY = os.getenv("KAKAO_REST_API_KEY")

if not API_KEY:
    raise ValueError("REST API 키가 설정되지 않았습니다.")

HEADERS = {
    "Authorization": f"KakaoAK {API_KEY}"
}


# 장소명 또는 주소를 좌표로 변환
def get_coordinates(query, search_type="keyword"):

    if search_type not in ("keyword", "address"):
        raise ValueError("지원하지 않는 검색 방식입니다.")

    url = (
        "https://dapi.kakao.com/v2/local/search/"
        f"{search_type}.json"
    )

    response = requests.get(
        url,
        headers=HEADERS,
        params={"query": query},
        timeout=10
    )

    response.raise_for_status()

    documents = response.json()["documents"]

    if not documents:
        raise ValueError(f"검색 결과 없음: {query}")

    place = documents[0]

    return {
        "query": query,
        "name": place.get(
            "place_name", place["address_name"]
        ),
        "address": place.get("address_name"),
        "longitude": float(place["x"]),
        "latitude": float(place["y"])
    }
