"""서울교통공사 실시간운임정보 API 연동 및 샘플 수집.

실행: python subway_fare_test.py --origin 0150 --destination 0151
프로젝트 최상위 폴더의 .env 파일에 SUBWAY_FARE_API_KEY(Decoding)와
SUBWAY_FARE_API_URL(전체 Endpoint)을 설정하세요.
설치: python -m pip install python-dotenv
"""
import argparse
import json
import os
from pathlib import Path
from urllib.parse import urlencode, urlsplit
from urllib.request import urlopen
from urllib.error import HTTPError, URLError

from dotenv import load_dotenv


def find_project_env(start_dir=None):
    """Git 프로젝트 루트의 .env를 우선 사용하고, 없으면 가장 가까운 상위 .env를 찾습니다."""
    start = Path(start_dir).resolve() if start_dir is not None else Path(__file__).resolve().parent
    folders = (start, *start.parents)

    for folder in folders:
        if (folder / ".git").exists():
            env_file = folder / ".env"
            if env_file.is_file():
                return env_file
            # Git 경계를 넘어 다른 프로젝트의 .env를 읽지 않습니다.
            folders = folders[:folders.index(folder) + 1]
            break

    for folder in folders:
        env_file = folder / ".env"
        if env_file.is_file():
            return env_file
    return None


def load_api_config(env_path=None):
    """프로젝트 상위 폴더에서 설정을 불러옵니다."""
    env_path = Path(env_path) if env_path is not None else find_project_env()
    if env_path is not None:
        load_dotenv(env_path, override=False)
    api_key = os.getenv("SUBWAY_FARE_API_KEY", "").strip()
    api_url = os.getenv("SUBWAY_FARE_API_URL", "").strip()
    if not api_key or not api_url:
        raise RuntimeError("프로젝트 최상위 .env에 SUBWAY_FARE_API_KEY와 SUBWAY_FARE_API_URL을 설정하세요.")
    parts = urlsplit(api_url)
    if parts.scheme != "https" or parts.hostname != "apis.data.go.kr" or parts.query or parts.fragment:
        raise RuntimeError("SUBWAY_FARE_API_URL에 공식 HTTPS Endpoint 전체 주소만 입력하세요.")
    return api_key, api_url


def fetch_subway_fare(origin_code: str, destination_code: str, service_key: str, api_url: str) -> dict:
    """역 코드 기준 운임 조회. 역 코드 앞자리 0을 유지합니다."""
    params = {
        "serviceKey": service_key,
        "pageNo": 1,
        "numOfRows": 10,
        "dataType": "JSON",
        "dptreStnCd": origin_code,
        "arvlStnCd": destination_code,
    }
    url = api_url + "?" + urlencode(params)
    try:
        with urlopen(url, timeout=20) as response:
            raw = response.read().decode("utf-8-sig")
    except HTTPError as exc:
        raise RuntimeError(f"HTTP {exc.code}: API 승인 상태 및 인증키를 확인하세요.") from None
    except (URLError, TimeoutError):
        raise RuntimeError("API 연결 실패 또는 시간 초과") from None

    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        raise RuntimeError("JSON이 아닌 응답입니다. 인증키, 승인 상태, API 오류를 확인하세요.") from None
    if not isinstance(data, dict):
        raise RuntimeError("예상하지 못한 응답 구조")
    envelope = data.get("response", data)
    header = envelope.get("header", {}) if isinstance(envelope, dict) else {}
    if isinstance(header, dict):
        code = header.get("resultCode")
        if code is not None and str(code) not in ("00", "0", "0000"):
            raise RuntimeError(f"API 오류 코드: {code}")
    return data


def find_fare_rows(node):
    """실제 응답의 items/item 중첩 구조가 달라도 운임 레코드를 탐색."""
    if isinstance(node, dict):
        if "gnrlCardFare" in node:
            yield node
        else:
            for value in node.values():
                yield from find_fare_rows(value)
    elif isinstance(node, list):
        for value in node:
            yield from find_fare_rows(value)


def main():
    parser = argparse.ArgumentParser(description="지하철 역 간 운임 API 샘플 테스트")
    parser.add_argument("--origin", default="0150", help="출발역 코드")
    parser.add_argument("--destination", default="0151", help="도착역 코드")
    parser.add_argument("--output", default="subway_fare_sample.json", help="샘플 응답 저장 파일")
    args = parser.parse_args()

    try:
        key, api_url = load_api_config()
        data = fetch_subway_fare(args.origin, args.destination, key, api_url)
    except RuntimeError as exc:
        parser.exit(1, f"조회 실패: {exc}\n")

    output = Path(args.output)
    output.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"원본 응답 저장: {output}")

    rows = list(find_fare_rows(data))
    if not rows:
        parser.exit(1, "운임 레코드가 확인되지 않았습니다. 저장된 응답을 검토하세요.\n")

    for row in rows:
        print(f"출발역: {row.get('dptreStnNm', args.origin)}")
        print(f"도착역: {row.get('arvlStnNm', args.destination)}")
        print(f"성인 교통카드 운임: {row['gnrlCardFare']}원")
        print(f"기준일: {row.get('crtrYmd', '미제공')}")
        print("-" * 30)


if __name__ == "__main__":
    main()
