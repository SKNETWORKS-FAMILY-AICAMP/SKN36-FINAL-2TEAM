from pathlib import Path

import requests

ROOT_DIR = Path(__file__).resolve().parents[2]
OUTPUT_DIR = ROOT_DIR / "data/storage/raw"

TARGETS = [
    {
        "name": "주택임대차보호법 해설집",
        "filename": "rental_law_guide.pdf",
        "url": "https://mojhome.moj.go.kr/bbs/moj/118/415199/download.do",
        "params": {},
    },
    {
        "name": "공인중개사법",
        "filename": "real_estate_agent_act.pdf",
        "url": "https://www.law.go.kr/LSW/lsPdfPrint.do",
        "params": {
            "lsiSeq": "283713",
            "efYd": "20260828",
            "efGubun": "Y",
            "ancYnChk": "0",
            "joAllCheck": "Y",
            "joEfOutPutYn": "on",
            "bylChaChk": "N",
            "mokChaChk": "N",
        },
    },
]


def collect_pdf(session, target):
    response = session.get(
        target["url"],
        params=target["params"],
        timeout=(10, 120),
    )
    response.raise_for_status()

    print(
        f"HTTP={response.status_code} | "
        f"TYPE={response.headers.get('Content-Type')} | "
        f"SIZE={len(response.content):,}"
    )

    # HTML 오류 페이지가 PDF로 저장되는 것을 방지
    if not response.content.startswith(b"%PDF-"):
        raise ValueError(f"PDF 응답 오류: {target['name']}")

    path = OUTPUT_DIR / target["filename"]
    temp_path = path.with_suffix(".tmp")

    try:
        temp_path.write_bytes(response.content)
        temp_path.replace(path)
    finally:
        temp_path.unlink(missing_ok=True)

    print(f"COLLECT: PASS | {target['name']}")
    print(f"SAVED: {path.name}")


def main():
    try:
        OUTPUT_DIR.mkdir(parents=True, exist_ok=True)

        print("=== DATA COLLECTION ===")

        with requests.Session() as session:
            session.headers.update({
                "User-Agent": "Mozilla/5.0",
            })

            for target in TARGETS:
                collect_pdf(session, target)

        print("\nTOTAL DOCUMENTS: 2")
        print("COLLECTION: PASS")

    except (requests.RequestException, ValueError, OSError) as exc:
        print(f"COLLECTION: FAIL - {exc}")
        raise SystemExit(1) from None


if __name__ == "__main__":
    main()