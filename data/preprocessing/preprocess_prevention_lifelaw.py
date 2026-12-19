"""생활법령 분류 트리·규정 개요·연결 판례 전처리 (WBS-045, Issue #80).

입력: 수집기 생활법령 경로(raw/legal/prevention_cases/life_law) 또는 기존 스냅샷 ZIP/폴더
      분야 폴더 {csmSeq}/ 또는 {csmSeq}_{설명}/ 아래 rule_class.json, summary_p{n}.json, prec_list.json
출력:
- lifelaw_rule_nodes_cleaned.jsonl      분류 트리 노드 (CSM → CCF → CCI → CNPCLS)
- lifelaw_rule_summaries_cleaned.jsonl  규정 개요 (ov HTML 원문 + 정제 텍스트)
- lifelaw_precedent_links_cleaned.jsonl 분야별 연결 판례 (중첩 배열 평탄화)

원칙
- (ccfNo, cciNo, cnpClsNo)는 개요의 후보 키일 뿐이며 분야(csmSeq) 안에서 유일한지 검증한다.
- 트리는 부모 누락, 참조 오류(단계 불일치), 순환을 검사한다.
- 연결 판례는 판례 데이터셋과 연결하지 않는다 (handling 범위). precDp만 기계적으로 분해한다.
"""

import re
from collections import Counter
from pathlib import Path

import yaml

from data.preprocessing.prevention_living_common import (
    blank_to_none,
    check_result,
    html_to_text,
    nfc,
    protect_records,
    residual_pii_check,
    source_id_check,
    reconcile,
    tracking,
    unique_check,
)

VERSION = "1.1.0"
RULE_DATASET_ID = "lifelaw_rules"

FILE_PATTERN = r"(?:^|/)(\d+)(?:_[^/]*)?/(rule_class|summary_p(\d+)|prec_list)\.json$"

SOURCES_YAML = Path(__file__).resolve().parents[1] / "configs" / "sources.yaml"


def required_scope(path=SOURCES_YAML):
    """필수 생활분야 목록: sources.yaml lifelaw_rules params.csm_seqs (읽기만 함)."""
    config = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    for source in config.get("sources", []):
        if source.get("source_id") == RULE_DATASET_ID:
            return [str(s) for s in source["params"]["csm_seqs"]]
    raise ValueError("sources.yaml에 lifelaw_rules csm_seqs 없음")


LEVELS = {"CSM": 1, "CCF": 2, "CCI": 3, "CNPCLS": 4}
ROOT_PARENTS = {"", "0", None}

PREC_DP = re.compile(
    r"^\s*(?P<court>\S+)\s+(?P<date>\d{4}\.\s*\d{1,2}\.\s*\d{1,2}\.?)\s*"
    r"(?P<kind>선고|자)?\s*(?P<case>.+?)\s*(?P<type>판결|결정|명령)?\s*$"
)
PREC_DP_NO_DATE = re.compile(r"^\s*(?P<court>\S+법원)\s+(?P<case>\d{2,4}[가-힣]{1,3}\d+)\s*$")

DESCRIPTIONS = {
    "csm_seq": "생활분야 일련번호 (csmSeq, 요청 분류 번호)",
    "node_seq": "분류 노드 seq (원천 고유값)",
    "parent_seq": "상위 노드 seq (최상위는 NULL)",
    "node_level": "분류 단계 (CSM, CCF, CCI, CNPCLS)",
    "tree_status": "트리 검증 결과 (OK, ORPHAN, PARENT_LEVEL_MISMATCH, CYCLE)",
    "path_names": "최상위부터 현재 노드까지 이름 목록 (트리에서 계산)",
    "candidate_key": "개요 후보 키 (ccfNo, cciNo, cnpClsNo). 분야 안 유일성 검증 대상",
    "overview_html": "규정 개요 HTML 원문 (ov)",
    "overview_text": "규정 개요 정제 텍스트",
    "tree_raw": "개요의 분류 경로 원문 (tree)",
    "rule_node_record_id": "같은 분야·키의 CNPCLS 노드 record_id (트리 대조용)",
    "precedent_display_raw": "연결 판례 표시 원문 (precDp)",
    "parsed_case_number": "precDp에서 기계적으로 분리한 사건번호 (판례 데이터셋과 연결하지 않음)",
}


def items_of(payload):
    body = ((payload or {}).get("response") or {}).get("body") or {}
    items = (body.get("items") or {}).get("item")
    if items is None:
        items = []
    return (items if isinstance(items, list) else [items]), body


def as_list(value):
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def collect_files(bundle):
    """분야별 파일 묶음 {csmSeq: {"folder": 폴더명, "rule_class": f, "summaries": [(page, f)], "prec_list": f}}."""
    areas = {}

    for file, matched in bundle.match(FILE_PATTERN):
        csm, kind, page = matched.group(1), matched.group(2), matched.group(3)
        folder = file.name.rsplit("/", 2)[-2]
        area = areas.setdefault(csm, {"folder": folder, "summaries": []})
        if kind.startswith("summary_p"):
            area["summaries"].append((int(page), file))
        else:
            area[kind] = file

    for area in areas.values():
        area["summaries"].sort(key=lambda x: x[0])

    return areas


def parse_prec_dp(value):
    """'대법원 2022.2.11. 선고 2021다283834 판결' → 법원·선고일·사건번호 (형식이 다르면 status=UNPARSED)."""
    if not value:
        return {"parse_status": "EMPTY"}

    matched = PREC_DP.match(value)
    if not matched:
        # 선고일이 없는 표시 (예: '대법원 2012도12363'): 법원·사건번호만 분리
        short = PREC_DP_NO_DATE.match(value)
        if short:
            return {
                "parse_status": "PARSED_WITHOUT_DATE",
                "court_name_raw": short.group("court"),
                "decision_date": None,
                "case_number_raw": short.group("case"),
            }
        return {"parse_status": "UNPARSED"}

    year, month, day = (int(x) for x in re.findall(r"\d+", matched.group("date")))

    try:
        from datetime import date
        decision_date = date(year, month, day).isoformat()
    except ValueError:
        return {"parse_status": "UNPARSED"}

    return {
        "parse_status": "PARSED",
        "court_name_raw": matched.group("court"),
        "decision_date": decision_date,
        "decision_kind_raw": matched.group("kind"),
        "case_number_raw": matched.group("case"),
        "decision_type_raw": matched.group("type"),
    }


# =========================
# 1. 분류 트리
# =========================


def build_nodes(areas, scope, collection_type, counts, rejected):
    nodes = []

    for csm, area in sorted(areas.items()):
        file = area.get("rule_class")
        if file is None:
            continue

        items, body = items_of(file.json())
        area["rule_class_total"] = body.get("totalCount")
        area["rule_class_items"] = len(items)
        seen = set()

        for row, item in enumerate(items, 1):
            counts["input"] += 1
            locator = f"{file.name}#item[{row}]"
            seq = str(item.get("seq") or "").strip()
            level = item.get("cls")

            if csm not in scope:
                counts["out_of_scope"] += 1
                continue
            if not seq or level not in LEVELS or str(item.get("csmSeq")) != csm:
                counts["rejected"] += 1
                rejected.append(_reject(RULE_DATASET_ID, file, locator, seq or None, "INVALID_RULE_NODE"))
                continue
            if seq in seen:
                counts["duplicate"] += 1
                continue
            seen.add(seq)
            counts["accepted"] += 1

            parent = str(item.get("upseq") or "").strip()
            nodes.append({
                "_file": file, "_row": row, "_locator": locator,
                "csm_seq": csm,
                "node_seq": seq,
                "parent_seq": None if parent in ROOT_PARENTS else parent,
                "parent_seq_raw": item.get("upseq"),
                "node_level": level,
                "node_depth_expected": LEVELS[level],
                "ccf_no": item.get("ccfNo"),
                "cci_no": item.get("cciNo"),
                "cnp_cls_no": item.get("cnpClsNo"),
                "node_name": nfc(item.get("nm")),
                "link_url": blank_to_none(item.get("linkUrl")),
                "service_yn": item.get("srvYn"),
                "source_collection_type": collection_type,
            })

    return finish_nodes(nodes)


def finish_nodes(nodes):
    """부모 누락·단계 불일치·순환을 검사하고 경로를 계산한다."""
    index = {(n["csm_seq"], n["node_seq"]): n for n in nodes}
    records = []

    for node in nodes:
        warnings, status = [], "OK"
        parent_key = (node["csm_seq"], node["parent_seq"])

        if node["parent_seq"] is None:
            if node["node_level"] != "CSM":
                warnings.append("ROOT_LEVEL_MISMATCH")
                status = "PARENT_LEVEL_MISMATCH"
        elif parent_key not in index:
            warnings.append("ORPHAN_NODE")
            status = "ORPHAN"
        elif LEVELS[index[parent_key]["node_level"]] != LEVELS[node["node_level"]] - 1:
            warnings.append("PARENT_LEVEL_MISMATCH")
            status = "PARENT_LEVEL_MISMATCH"

        # 최상위까지 따라가며 경로 계산 + 순환 검사
        path, visited, current = [], set(), node
        while current is not None:
            key = (current["csm_seq"], current["node_seq"])
            if key in visited:
                status = "CYCLE"
                warnings.append("TREE_CYCLE")
                break
            visited.add(key)
            path.append(current["node_name"])
            parent = current["parent_seq"]
            current = index.get((current["csm_seq"], parent)) if parent else None

        file, row, locator = node.pop("_file"), node.pop("_row"), node.pop("_locator")
        records.append({
            **tracking(
                RULE_DATASET_ID, VERSION,
                record_key=("rule_node", node["csm_seq"], node["node_seq"]),
                source_record_id=node["node_seq"],
                source_file=file,
                locator=locator,
                row_number=row,
                warnings=warnings,
                fail=status == "CYCLE",
            ),
            **node,
            "path_names": list(reversed(path)) if status != "CYCLE" else None,
            "node_depth_observed": len(path) if status != "CYCLE" else None,
            "tree_status": status,
        })

    return records


# =========================
# 2. 규정 개요
# =========================


def build_summaries(areas, scope, node_index, collection_type, counts, rejected):
    records = []

    for csm, area in sorted(areas.items()):
        seen = set()
        area["summary_totals"] = []
        area["summary_items"] = 0

        for page, file in area["summaries"]:
            items, body = items_of(file.json())
            area["summary_totals"].append(body.get("totalCount"))
            area["summary_items"] += len(items)

            for row, item in enumerate(items, 1):
                counts["input"] += 1
                locator = f"{file.name}#item[{row}]"
                key = (str(item.get("ccfNo")), str(item.get("cciNo")), str(item.get("cnpClsNo")))

                if csm not in scope:
                    counts["out_of_scope"] += 1
                    continue
                if str(item.get("csmSeq")) != csm or "None" in key:
                    counts["rejected"] += 1
                    rejected.append(_reject(RULE_DATASET_ID, file, locator, None, "INVALID_SUMMARY_KEY"))
                    continue

                warnings = []
                duplicate_key = key in seen
                if duplicate_key:
                    # 후보 키가 유일하지 않으면 덮어쓰지 않고 행 위치를 키에 포함해 보존한다
                    warnings.append("CANDIDATE_KEY_NOT_UNIQUE")
                seen.add(key)

                node = node_index.get((csm, *key))
                if node is None:
                    warnings.append("NO_MATCHING_RULE_NODE")

                ov_html = blank_to_none(item.get("ov"))
                text = html_to_text(ov_html)
                if text is None:
                    warnings.append("EMPTY_OVERVIEW")

                record_key = ("summary", csm, *key) + ((page, row) if duplicate_key else ())
                counts["accepted"] += 1
                records.append({
                    **tracking(
                        RULE_DATASET_ID, VERSION,
                        record_key=record_key,
                        source_record_id="|".join(key),
                        source_record_id_status="CANDIDATE_KEY",
                        source_file=file,
                        locator=locator,
                        row_number=row,
                        warnings=warnings,
                    ),
                    "source_collection_type": collection_type,
                    "csm_seq": csm,
                    "summary_page": page,
                    "ccf_no": key[0],
                    "cci_no": key[1],
                    "cnp_cls_no": key[2],
                    "candidate_key": list(key),
                    "candidate_key_unique": not duplicate_key,
                    "title": nfc(item.get("title")),
                    "tree_raw": item.get("tree"),
                    "tree_path": [p for p in (item.get("tree") or "").split(">") if p.strip()],
                    "overview_html": ov_html,
                    "overview_text": text,
                    "detail_url": blank_to_none(item.get("cnpClsNmLink")),
                    "rule_node_record_id": node["record_id"] if node else None,
                })

    return records


# =========================
# 3. 연결 판례
# =========================


def build_links(areas, scope, node_index, collection_type, counts, rejected):
    records = []

    for csm, area in sorted(areas.items()):
        file = area.get("prec_list")
        if file is None:
            continue

        outer, body = items_of(file.json())
        area["prec_list_total"] = body.get("totalCount")
        area["prec_list_flattened"] = 0
        area["prec_list_other_keys"] = Counter()
        seen = Counter()

        for outer_row, group in enumerate(outer, 1):
            for name, value in (group or {}).items():
                if name != "LifeSuperMePrecedentPrecListItem":
                    area["prec_list_other_keys"][name] += len(as_list(value))

            for inner_row, item in enumerate(as_list((group or {}).get("LifeSuperMePrecedentPrecListItem")), 1):
                counts["input"] += 1
                area["prec_list_flattened"] += 1
                locator = f"{file.name}#item[{outer_row}].LifeSuperMePrecedentPrecListItem[{inner_row}]"
                key = (str(item.get("ccfNo")), str(item.get("cciNo")), str(item.get("cnpClsNo")), str(item.get("precNo")))

                if csm not in scope:
                    counts["out_of_scope"] += 1
                    continue
                if str(item.get("csmSeq")) != csm:
                    counts["rejected"] += 1
                    rejected.append(_reject(RULE_DATASET_ID, file, locator, None, "CSM_SEQ_MISMATCH"))
                    continue

                warnings = []
                seen[key] += 1
                if seen[key] > 1:
                    warnings.append("LINK_KEY_NOT_UNIQUE")

                node = node_index.get((csm, *key[:3]))
                if node is None:
                    warnings.append("NO_MATCHING_RULE_NODE")

                parsed = parse_prec_dp(item.get("precDp"))
                if parsed["parse_status"] == "UNPARSED":
                    warnings.append("PRECEDENT_DISPLAY_UNPARSED")
                elif parsed["parse_status"] == "PARSED_WITHOUT_DATE":
                    warnings.append("PRECEDENT_DISPLAY_WITHOUT_DATE")

                summary_text = html_to_text(item.get("precGst"))
                items_text = html_to_text(item.get("judItm"))

                record_key = ("prec_link", csm, *key) + ((outer_row, inner_row) if seen[key] > 1 else ())
                counts["accepted"] += 1
                records.append({
                    **tracking(
                        RULE_DATASET_ID, VERSION,
                        record_key=record_key,
                        source_record_id="|".join(key),
                        source_record_id_status="CANDIDATE_KEY",
                        source_file=file,
                        locator=locator,
                        row_number=None,
                        warnings=warnings,
                    ),
                    "source_collection_type": collection_type,
                    "csm_seq": csm,
                    "outer_item_index": outer_row,
                    "inner_item_index": inner_row,
                    "ccf_no": key[0],
                    "cci_no": key[1],
                    "cnp_cls_no": key[2],
                    "prec_no": key[3],
                    "cci_name": nfc(item.get("cciNm")),
                    "cnp_cls_name": nfc(item.get("cnpClsNm")),
                    "precedent_display_raw": item.get("precDp"),
                    "parse_status": parsed["parse_status"],
                    "parsed_court_name_raw": parsed.get("court_name_raw"),
                    "parsed_decision_date": parsed.get("decision_date"),
                    "parsed_case_number": parsed.get("case_number_raw"),
                    "parsed_decision_type_raw": parsed.get("decision_type_raw"),
                    "judgment_items_raw": blank_to_none(item.get("judItm")),
                    "judgment_items_text": items_text,
                    "precedent_summary_raw": blank_to_none(item.get("precGst")),
                    "precedent_summary_text": summary_text,
                    "precedent_source_url": blank_to_none(item.get("precSrc")),
                    "other_source_fields": {
                        k: item.get(k) for k in
                        ("title", "titleLink", "tree", "flNm", "flSeq", "precFlSeq", "cnpClsNmLink")
                        if blank_to_none(item.get(k)) is not None
                    },
                    "rule_node_record_id": node["record_id"] if node else None,
                })

    return records


def _reject(dataset_id, file, locator, record_id, reason):
    return {
        "source_dataset_id": dataset_id,
        "source_file_name": file.name,
        "source_version": file.sha256,
        "source_locator": locator,
        "source_record_id": record_id,
        "reason_code": reason,
        "preprocessing_version": VERSION,
    }


# =========================
# 4. 실행
# =========================


def build(bundle, scope=None):
    """scope: 처리 대상 csmSeq 목록 (수집 manifest target_ids 또는 설정). None이면 입력 폴더 전체."""
    collection_type = bundle.info["source_collection_type"]
    areas = collect_files(bundle)
    # 입력 폴더에서 범위를 추정하지 않는다 (입력 0건이 PASS가 되는 문제 방지)
    scope = {str(s) for s in (scope or required_scope())}
    rejected = []

    counts = {name: Counter() for name in ("nodes", "summaries", "links")}
    nodes = build_nodes(areas, scope, collection_type, counts["nodes"], rejected)
    node_index = {
        (n["csm_seq"], str(n["ccf_no"]), str(n["cci_no"]), str(n["cnp_cls_no"])): n
        for n in nodes if n["node_level"] == "CNPCLS"
    }
    summaries = build_summaries(areas, scope, node_index, collection_type, counts["summaries"], rejected)
    links = build_links(areas, scope, node_index, collection_type, counts["links"], rejected)

    # 확정 개인정보 패턴: HTML 원문·정제 텍스트·하위 dict까지 마스킹, 실명 후보는 건수만
    nodes = protect_records(nodes)
    summaries = protect_records(summaries, ("overview_text",))
    links = protect_records(links, ("precedent_summary_text", "judgment_items_text"))

    results = {
        f"lifelaw_{name}_count_reconciliation": reconcile(name, input=c["input"], accepted=c["accepted"],
                                                          duplicate=c["duplicate"], rejected=c["rejected"],
                                                          out_of_scope=c["out_of_scope"])
        for name, c in counts.items()
    }
    results["rule_node_unique"] = unique_check(nodes, ("csm_seq", "node_seq"))
    results["rule_tree_integrity"] = check_result({
        "orphan_node": sum(n["tree_status"] == "ORPHAN" for n in nodes),
        "parent_level_mismatch": sum(n["tree_status"] == "PARENT_LEVEL_MISMATCH" for n in nodes),
        "cycle": sum(n["tree_status"] == "CYCLE" for n in nodes),
        "root_count_not_one": [
            csm for csm in sorted({n["csm_seq"] for n in nodes})
            if sum(1 for n in nodes if n["csm_seq"] == csm and n["parent_seq"] is None) != 1
        ],
    }, len(nodes))
    results["summary_candidate_key_unique"] = unique_check(summaries, ("csm_seq", "ccf_no", "cci_no", "cnp_cls_no"))
    results["summary_node_match"] = check_result(
        {"no_matching_rule_node": sum(r["rule_node_record_id"] is None for r in summaries)}, len(summaries)
    )

    total_errors = []
    for csm, area in sorted(areas.items()):
        if csm not in scope:
            continue
        for label, total, actual in (
            ("rule_class", area.get("rule_class_total"), area.get("rule_class_items")),
            ("summary", (area.get("summary_totals") or [None])[0], area.get("summary_items")),
            ("prec_list", area.get("prec_list_total"), area.get("prec_list_flattened")),
        ):
            if total is None or actual is None or int(total) != int(actual):
                total_errors.append(f"{csm}:{label} totalCount={total} actual={actual}")
    results["source_total_count"] = check_result({"total_count_mismatch": total_errors}, len(areas))

    missing = sorted(scope - set(areas))
    results["scope_coverage"] = check_result({"missing_csm_seq": missing}, len(scope))

    # 필수 응답 완전성: 파일 누락(INPUT_MISSING)과 공식 0건(OFFICIAL_ZERO)을 구분한다.
    # 분류·개요는 분야마다 1건 이상 필요, 연결 판례는 공식 0건 허용.
    response_status, response_errors = {}, []
    for csm in sorted(scope):
        area = areas.get(csm, {"summaries": []})
        status = {
            "rule_class": "INPUT_MISSING" if "rule_class" not in area
            else "OFFICIAL_ZERO" if not area.get("rule_class_items") else "PRESENT",
            "summary": "INPUT_MISSING" if not area["summaries"]
            else "OFFICIAL_ZERO" if not area.get("summary_items") else "PRESENT",
            "prec_list": "INPUT_MISSING" if "prec_list" not in area
            else "OFFICIAL_ZERO" if not area.get("prec_list_flattened") else "PRESENT",
        }
        response_status[csm] = status
        for kind, value in status.items():
            if value == "INPUT_MISSING" or (value == "OFFICIAL_ZERO" and kind != "prec_list"):
                response_errors.append(f"{csm}:{kind}:{value}")
    results["lifelaw_required_responses"] = {
        **check_result({"missing_or_empty_required_response": response_errors}, len(scope)),
        "response_status": response_status,
    }
    results["lifelaw_source_id"] = source_id_check(bundle, RULE_DATASET_ID)
    if bundle.info.get("source_collection_type") == "COLLECTOR_RUN":
        targets = {str(x) for x in bundle.info.get("collector_target_ids") or []}
        results["lifelaw_target_ids"] = check_result(
            {"target_ids_differ_from_required_scope": [] if targets == scope else [f"targets={sorted(targets)}"]},
            len(scope),
        )
    results["lifelaw_residual_pii"] = residual_pii_check(nodes + summaries + links)

    stats = {
        "csm_seqs": sorted(areas),
        "scope_csm_seqs": sorted(scope),
        "folder_labels": {csm: a["folder"] for csm, a in sorted(areas.items())},
        "per_area": {
            csm: {
                "rule_class_total": a.get("rule_class_total"),
                "rule_class_items": a.get("rule_class_items"),
                "summary_total": (a.get("summary_totals") or [None])[0],
                "summary_items": a.get("summary_items"),
                "summary_pages": len(a["summaries"]),
                "prec_list_total": a.get("prec_list_total"),
                "prec_list_flattened": a.get("prec_list_flattened"),
                "prec_list_other_keys": dict(a.get("prec_list_other_keys") or {}),
            }
            for csm, a in sorted(areas.items())
        },
        "counts": {k: dict(v) for k, v in counts.items()},
        "precedent_display_parse_status": dict(Counter(r["parse_status"] for r in links)),
        "pii_candidate_records": sum(1 for r in summaries + links if r["pii_candidate_count"]),
        "pii_detected_records": sum(1 for r in nodes + summaries + links if r["pii_detected_counts"]),
        "pii_masked_total": sum(sum(r["pii_masked_counts"].values()) for r in nodes + summaries + links),
        "pii_residual_total": sum(r["pii_residual_count"] for r in nodes + summaries + links),
    }

    used = [f for f, _ in bundle.match(FILE_PATTERN)]

    return {
        "lifelaw_rule_nodes_cleaned.jsonl": nodes,
        "lifelaw_rule_summaries_cleaned.jsonl": summaries,
        "lifelaw_precedent_links_cleaned.jsonl": links,
    }, rejected, results, stats, used
