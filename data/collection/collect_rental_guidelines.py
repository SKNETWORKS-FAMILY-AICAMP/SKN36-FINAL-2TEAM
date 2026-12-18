from pathlib import Path
from urllib.parse import urljoin

import requests
from bs4 import BeautifulSoup

ROOT_DIR = Path(__file__).resolve().parents[2]
OUTPUT_DIR = ROOT_DIR / "data/storage/raw"

MOLIT_URL = "https://www.molit.go.kr"

LEAFLET_URL = f"{MOLIT_URL}/USR/policyData/dtl.jsp?id=4679"
CHECKLIST_URL = f"{MOLIT_URL}/USR/NEWS/dtl.jsp?id=95091157"

RISK_URL = "https://www.cppb.go.kr/bbs/moj/182/491758/download.do"


def find_pdf(session, page_url, keyword, exclude=""):
    response = session.get(page_url, timeout=(10, 60))
    response.raise_for_status()

    soup = BeautifulSoup(response.content, "html.parser")

    for link in soup.select("a[href]"):
        text = link.get_text(" ", strip=True)
        href = link["href"]

        if keyword not in text or ".pdf" not in text.lower():
            continue

        if exclude and exclude in text:
            continue

        url = urljoin(response.url, href)

        if url.startswith("https://"):
            return url

    raise ValueError(f"PDF 첨부파일 검색 실패: {keyword}")


def collect_pdf(session, filename, url):
    response = session.get(url, timeout=(10, 120))
    response.raise_for_status()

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

            targets = [
                (
                    "rental_contract_leaflet.pdf",
                    find_pdf(
                        session, LEAFLET_URL,
                        "리플렛",
                    ),
                ),
                (
                    "rental_checklist_20250828.pdf",
                    find_pdf(
                        session, CHECKLIST_URL,
                        "체크리스트",
                    ),
                ),
                (
                    "rental_safety_333_20250828.pdf",
                    find_pdf(
                        session, CHECKLIST_URL,
                        "안심",
                        exclude="체크리스트",
                    ),
                ),
                (
                    "rental_risk_20260310.pdf",
                    RISK_URL,
                ),
            ]

            for filename, url in targets:
                collect_pdf(session, filename, url)

        print("\nTOTAL DOCUMENTS: 4")
        print("COLLECTION: PASS")

    except (requests.RequestException, ValueError, OSError) as exc:
        print(f"COLLECTION: FAIL - {exc}")
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()