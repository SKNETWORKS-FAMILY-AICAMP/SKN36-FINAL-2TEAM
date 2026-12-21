import re
import sys
import unicodedata
from html import unescape
from collections import Counter, defaultdict
from datetime import datetime
from xml.etree import ElementTree as ET

import requests

from data.collection.collect_rental_laws import (
    API_OC, BASE_URL, request_api, as_list,
)
from data.common.manifest import (
    new_run_id, now_kst, read_json, file_entry, write_manifest,
)
from data.common.promotion import DATA, staging, token, verify
from data.common.validation import read_records
from data.common.redaction import redact_text


def api_date(value):
    return datetime.strptime(str(value), "%Y%m%d").date().isoformat()


def fetch_body(session, law):
    errors = []

    for key, value in (
        ("MST", law["법령일련번호"]),
        ("ID", law["법령ID"]),
    ):
        try:
            response = session.get(
                f"{BASE_URL}/lawService.do",
                params={
                    "OC": API_OC,
                    "target": "eflaw",
                    "type": "XML",
                    "efYd": law["시행일자"],
                    key: value,
                },
                timeout=(10, 60),
            )
            response.raise_for_status()

            try:
                body = ET.fromstring(response.content)

                if body.find("기본정보") is not None:
                    return body

            except ET.ParseError:
                pass

            message = re.sub(r"<[^>]+>", " ", response.text)
            message = " ".join(unescape(message).split())
            message = redact_text(message, [API_OC])[:300]

            errors.append(
                f"{key}: HTTP={response.status_code}, "
                f"TYPE={response.headers.get('Content-Type')}, "
                f"BODY={message}"
            )

            if "미신청된" in message:
                break

        except requests.RequestException as exc:
            errors.append(f"{key}: {type(exc).__name__}")

    raise ValueError(" | ".join(errors))


def compare_articles(local, articles):
    def normalize(text):
        if not isinstance(text, str):
            raise ValueError("Invalid article text")

        return " ".join(unicodedata.normalize("NFC", text).split())

    remote = [
        a for a in articles
        if a.findtext("조문여부") == "조문"
    ]

    left = {
        r["article_code"]: normalize(r["article_text"])
        for r in local
    }

    right = {
        a.findtext("조문번호").zfill(4)
        + (a.findtext("조문가지번호") or "0").zfill(2):
        normalize(a.findtext("조문내용"))
        for a in remote
    }

    if (
        not left or not right
        or len(left) != len(local)
        or len(right) != len(remote)
    ):
        raise ValueError("Invalid article identifiers")

    common = left.keys() & right.keys()

    return {
        "status": "MATCH" if left == right else "MISMATCH",
        "local_count": len(left),
        "official_count": len(right),
        "matched": sum(left[k] == right[k] for k in common),
        "changed": sorted(k for k in common if left[k] != right[k]),
        "added": sorted(right.keys() - left.keys()),
        "removed": sorted(left.keys() - right.keys()),
    }


def check_edition(session, row, today, local_articles):
    result = request_api(
        session, "lawSearch.do", "eflaw",
        query=row["law_name"], display=100, nw=3,
    )["LawSearch"]

    laws = as_list(result.get("law"))

    if int(result["totalCnt"]) != len(laws):
        raise ValueError("Incomplete search results")

    matched = [
        law for law in laws
        if int(law["법령ID"]) == int(row["law_id"])
        and law["현행연혁코드"] == "현행"
        and api_date(law["시행일자"]) <= today
    ]

    if len(matched) != 1:
        return "UNKNOWN", {}

    law = matched[0]

    current = {
        "mst": int(law["법령일련번호"]),
        "effective_from": api_date(law["시행일자"]),
        "promulgated_at": api_date(law["공포일자"]),
        "promulgation_number": int(law["공포번호"]),
    }

    local = {
        "mst": int(row["law_mst"]),
        "effective_from": row["effective_from"],
        "promulgated_at": row["promulgated_at"],
        "promulgation_number": int(row["promulgation_number"]),
    }

    differences = {
        key: {"local": local[key], "official": value}
        for key, value in current.items()
        if local[key] != value
    }

    official = {
        **{f"current_{k}": v for k, v in current.items()},
        "differences": differences,
        "body_metadata_status": "API_ERROR",
        "article_comparison": {"status": "NOT_RUN"},
    }

    # 공식 시행일 기준 본문 검증
    try:
        body = fetch_body(session, law)
        meta = body.find("기본정보")
        articles = body.findall("./조문/조문단위")

        if meta is None or not articles:
            raise ValueError("Missing body structure")

        count = sum(
            a.findtext("조문여부") == "조문"
            and bool(a.findtext("조문내용"))
            for a in articles
        )

        body_date = api_date(meta.findtext("시행일자"))

        valid = (
            int(meta.findtext("법령ID")) == int(row["law_id"])
            and meta.findtext("법령명_한글") == row["law_name"]
            and body_date == current["effective_from"]
            and api_date(meta.findtext("공포일자"))
            == current["promulgated_at"]
            and int(meta.findtext("공포번호"))
            == current["promulgation_number"]
            and count > 0
        )

        official.update({
            "body_effective_from": body_date,
            "body_article_count": count,
            "body_metadata_status": "MATCH" if valid else "MISMATCH",
        })

        # 공식 본문과 기존 조문 텍스트 비교
        if valid:
            try:
                official["article_comparison"] = compare_articles(
                    local_articles, articles
                )

            except (ValueError, TypeError, AttributeError, KeyError) as exc:
                official["article_comparison"] = {
                    "status": "UNVERIFIABLE",
                    "error_type": type(exc).__name__,
                }

    except (requests.RequestException, ET.ParseError,
            ValueError, TypeError) as exc:
        official["body_error_type"] = type(exc).__name__
        official["body_error_message"] = redact_text(
            str(exc), [API_OC]
        )
        print("  ERROR:", official["body_error_message"])

    if differences:
        print("  DIFFERENCES:", differences)

    print(
        "  BODY:", official["body_metadata_status"],
        official.get("body_effective_from", ""),
        official.get("body_article_count", ""),
    )

    print("  ARTICLES:", official["article_comparison"])

    return (
        "EDITION_MISMATCH" if differences
        else "CURRENT_METADATA_MATCH"
    ), official


def next_action(status, official):
    article_status = official.get("article_comparison", {}).get("status")

    if (
        status not in ("CURRENT_METADATA_MATCH", "EDITION_MISMATCH")
        or official.get("body_metadata_status") != "MATCH"
        or article_status not in ("MATCH", "MISMATCH")
    ):
        return "VERIFICATION_REQUIRED"

    if status == "EDITION_MISMATCH" or article_status == "MISMATCH":
        return "RECOLLECT_REQUIRED"

    return "DETAILED_REVIEW_REQUIRED"


def main(source_run):
    token(source_run)

    if not API_OC:
        raise ValueError("LAW_API_OC 설정 필요")

    folder = DATA / "validation/legal_rag"
    source = DATA / staging("legal_rag", source_run) / "law_records.jsonl"

    manifest = read_json(
        folder / "handling/runs" / source_run / "manifest.json"
    )

    if (manifest["dataset_id"], manifest["run_id"]) != (
        "legal_rag", source_run
    ):
        raise ValueError("Source run mismatch")

    entry = file_entry(source, DATA)

    if entry not in manifest["outputs"]:
        raise ValueError("Source integrity mismatch")

    today = now_kst()[:10]
    results = []
    records = read_records(source)
    article_groups = defaultdict(list)

    for row in records:
        if row["record_type"] == "article":
            article_groups[row["law_edition_id"]].append(row)

    with requests.Session() as session:
        for row in records:
            if row["record_type"] != "metadata":
                continue

            print(f"\nLAW: {row['law_name']}")

            try:
                status, official = check_edition(
                    session, row, today,
                    article_groups[row["law_edition_id"]],
                )

            except (requests.RequestException,
                    ValueError, KeyError, TypeError) as exc:
                status = "API_ERROR"
                official = {
                    "error_type": type(exc).__name__,
                }

            results.append({
                **{
                    k: row[k] for k in (
                        "law_id", "law_name",
                        "law_mst", "law_edition_id",
                    )
                },
                **official,
                "edition_status": status,
                "next_action": next_action(status, official),
                "service_eligible": False,
            })

            print("  EDITION:", status)
            print("  NEXT ACTION:", results[-1]["next_action"])

    if not results:
        raise ValueError("No law editions")

    verify(DATA, [entry])

    run_id = new_run_id()
    output = folder / "edition_verification/runs" / run_id
    output.mkdir(parents=True, exist_ok=False)

    counts = dict(Counter(
        r["edition_status"] for r in results
    ))

    body_counts = dict(Counter(
        r.get("body_metadata_status", "NOT_RUN")
        for r in results
    ))

    article_counts = dict(Counter(
        r.get("article_comparison", {}).get("status", "NOT_RUN")
        for r in results
    ))

    action_counts = dict(Counter(r["next_action"] for r in results))

    write_manifest(
        output / "edition_verification_report.json",
        {
            "dataset_id": "legal_rag",
            "run_id": run_id,
            "source_run_id": source_run,
            "reference_date": today,
            "verified_at": now_kst(),
            "source": entry,
            "counts": counts,
            "body_counts": body_counts,
            "article_counts": article_counts,
            "action_counts": action_counts,
            "results": results,
            "service_eligibility": "PENDING",
        },
        secrets=[API_OC],
    )

    print("\n=== VERIFICATION COMPLETE ===")
    print("TOTAL EDITIONS:", len(results))
    print("EDITION RESULT:", counts)
    print("BODY RESULT:", body_counts)
    print("ARTICLE RESULT:", article_counts)
    print("ACTION RESULT:", action_counts)
    print("SERVICE ELIGIBILITY: PENDING")
    print("OUTPUT:", output)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("Usage: verify_law_editions <source_run>")

    main(sys.argv[1])