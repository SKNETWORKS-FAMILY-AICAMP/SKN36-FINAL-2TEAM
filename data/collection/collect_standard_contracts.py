from pathlib import Path

import requests

ROOT_DIR = Path(__file__).resolve().parents[2]
OUTPUT_DIR = ROOT_DIR / "data/storage/raw"

BASE_URL = "https://www.moj.go.kr/bbs/moj/118"

TARGETS = {
    "standard_contract_20231006.pdf": f"{BASE_URL}/459550/download.do",
    "standard_contract_20230418.pdf": f"{BASE_URL}/452786/download.do",
    "standard_contract_20221121.pdf": f"{BASE_URL}/447218/download.do",
}


def collect_pdf(session, filename, url):
    response = session.get(url, timeout=(10, 120))
    response.raise_for_status()

    # HTML 오류 페이지 저장 방지
    if not response.content.startswith(b"%PDF-"):
        raise ValueError(f"PDF 응답 오류: {filename}")

    path = OUTPUT_DIR / filename
    temp_path = path.with_suffix(".tmp")

    try:
        temp_path.write_bytes(response.content)
        temp_path.replace(path)
    finally:
        temp_path.unlink(missing_ok=True)

    print(f"COLLECT: PASS | {filename}")
    print(f"SIZE: {path.stat().st_size:,} bytes")


def main():
    try:
        OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

        print("=== DATA COLLECTION ===")

        with requests.Session() as session:
            session.headers.update({
                "User-Agent": "Mozilla/5.0"
            })

            for filename, url in TARGETS.items():
                collect_pdf(session, filename, url)

        print(f"\nTOTAL DOCUMENTS: {len(TARGETS)}")
        print("COLLECTION: PASS")

    except (requests.RequestException, ValueError, OSError) as exc:
        print(f"COLLECTION: FAIL - {exc}")
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()