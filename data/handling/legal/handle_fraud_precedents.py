"""fraud_cases 판례 핸들링 (Issue #89).

- precedent_master: 판례 425건 전부 유지. 전부 전세사기 판례로 단정하지 않고 관련성 후보·근거만 기록한다.
- precedent_law_links: 참조조문을 판례 × 쟁점 × 법령 × 조문 단위로 파싱하고, 법령명 일치·조문 일치·적용 판본(확인 불가)을 구분한다.
- precedent_reference_links: 참조판례를 법원 + 선고일 + 사건번호로 대조한다. 사건번호 단독 매칭은 하지 않는다.

본문은 복사하지 않는다. 판시사항·판결요지는 위험 유형 키워드 대조에만 사용하고 출력에는 위치(locator)만 남긴다.
"""
import re
from collections import Counter, defaultdict
from datetime import date

from data.common.promotion import digest

DATASET = "fraud_cases"
NOT_PROVIDED = "NOT_PROVIDED_NO_SOURCE_FIELD"
TEXT_FIELDS = ("holding_text", "summary_text")  # 판시사항, 판결요지 (당사자 섹션 제외)

# 법령 링크 상태
EDITION_STATUSES = {
    "APPLICABLE_EDITION_NOT_AVAILABLE", "OLD_VERSION_EXPLICIT", "LAW_NOT_IN_CORPUS",
    "ARTICLE_NOT_FOUND_IN_EDITION", "APPLICABLE_EDITION_UNVERIFIED",
    "NOT_EVALUATED_LAW_UNRESOLVED", "NOT_EVALUATED_NO_ARTICLE",
}
LAW_LINK_STATUSES = {
    "CANDIDATE", "UNRESOLVED_LAW", "UNRESOLVED_ARTICLE", "UNRESOLVED_EDITION", "UNRESOLVED_PARSE",
}
# 인용 한 건의 법령명 결정 근거
CITATION_PARSE_STATUSES = {
    "LAW_NAME_PARSED",          # 조문 바로 앞에 법령명이 있음
    "EXPLICIT_SAME_LAW",        # "같은 법", "동법" 등 명시적 생략
    "EXPLICIT_CURRENT_SAME_LAW",# 괄호 안 "(현행 제n조 참조)": 바깥 인용 법령의 현행 조문
    "CONTINUATION",             # 구분자·항호목만 있는 단순 연속 나열 → 앞 법령
    "LAW_NAME_UNPARSED",        # 새 표현이 있으나 법령명으로 해석하지 못함 → 미해소
    "NO_PRECEDING_LAW",         # 앞 법령명 없이 조문만 있음 → 미해소
    "PRECEDING_LAW_UNRESOLVED", # 연속 나열이지만 앞 인용의 법령명이 미해소 → 미해소
    "LAW_WITHOUT_ARTICLE",      # 법령명만 있고 조문이 없음
    "UNPARSED_FRAGMENT",        # 조문·법령명으로 해석하지 못한 구간
}
RESOLVED_PARSE = {"LAW_NAME_PARSED", "EXPLICIT_SAME_LAW", "EXPLICIT_CURRENT_SAME_LAW", "CONTINUATION"}
CITATION_CONTEXTS = {"MAIN", "CURRENT_LAW_NOTE_IN_PARENTHESIS"}
REFERENCE_STATUSES = {
    "INTERNAL_MATCHED", "INTERNAL_AMBIGUOUS", "SELF_REFERENCE", "COURT_MISMATCH_UNRESOLVED",
    "COURT_MISSING_UNRESOLVED", "EXTERNAL_UNRESOLVED", "PARSE_FAILED",
}
SCOPE_STATUSES = {"IN_SCOPE_CANDIDATE", "NEEDS_REVIEW", "LOW_RELEVANCE", "OUT_OF_SCOPE_CANDIDATE"}

ARTICLE = re.compile(r"제\s*(\d+)\s*조(?:\s*의\s*(\d+))?")
ISSUE = re.compile(r"^\s*(?:[\[［](\d+)[\]］]|((?:[가-하]\s*\.\s*)+))\s*")
SEGMENT_SEP = re.compile(r"\s*/\s*(?=[\[［]\d+[\]］])|\s+/\s*")
SUB_UNIT_TOKEN = re.compile(r"제\s*(\d+)\s*(항|호|목)(?:\s*의\s*(\d+))?")
BRACKET = re.compile(r"[\[［][^\]］]*[\]］]")
CURRENT_NOTE = re.compile(r"\(\s*현행[^()]*\)")      # "(현행 삭제)" 등 조문 없는 현행 주석
ADDENDUM_ONLY = re.compile(r"^부칙\s*(?:\([^()]*\))?$")
DATE_TOKEN = re.compile(r"\d+\.\s*")
CONTINUATION_WORDS = re.compile(r"^(?:(?:및|또는|내지|부터|까지|등|현행|각|~|∼|-|·|ㆍ)\s*)+|(?:\s*(?:및|또는|내지|부터|까지|등|참조|~|∼))+$")
SAME_LAW = re.compile(r"^(?:같은\s*법|동\s*법)(?:\s*(?P<sub>시행령|시행규칙))?(?:\s*(?P<addendum>부칙))?$")
LAW_NAME = re.compile(
    r"^(?P<old>구\s*)?(?P<name>[가-힣A-Za-z·ㆍ\s]*?(?:법률|법|령|규칙|규정))\s*(?P<addendum>부칙)?\s*"
    r"(?P<paren>\([^()]*\))?$"
)
OLD_PAREN = re.compile(r"개정되기\s*전|전의\s*것|폐지되기\s*전|시행\s*전")

CASE_NUMBER = re.compile(r"\d{2,4}\s*[가-힣]{1,3}\s*\d+")
REFERENCE = re.compile(
    r"(?:(?P<court>[가-힣]+(?:법원|재판소)(?:\s*[가-힣]+지원)?)\s*)?"
    r"(?P<y>\d{4})\s*\.\s*(?P<m>\d{1,2})\s*\.\s*(?P<d>\d{1,2})\s*\.?\s*(?:자|선고)?\s*"
    r"(?P<nums>\d{2,4}\s*[가-힣]{1,3}\s*\d+(?:\s*,\s*\d{2,4}\s*[가-힣]{1,3}\s*\d+)*)"
    r"\s*(?P<kind>전원합의체\s*판결|전원합의체\s*결정|판결|결정|명령)?"
)


def make_hid(kind, *keys):
    return digest([DATASET, kind, *keys])


def compact(text):
    """비교용 정규화 값: BOM·공백 제거. 원문 필드는 그대로 둔다."""
    return re.sub(r"\s+", "", text.replace("﻿", "")) if isinstance(text, str) else None


def inherit(src):
    """원천의 개인정보·이용 상태를 그대로 승계한다. 핸들링 성공은 서비스 승인이 아니다."""
    return {
        "pii_review_status": src["pii_review_status"],
        "service_use_status": src["service_use_status"],
        "source_quality_status": src["quality_status"],
        "service_eligible": False,
    }


# ---------------------------------------------------------------- 참조조문

def issue_label(match):
    """쟁점 표시 → 문자열 라벨 ("[1]" → "1", "가." → "가", "가.나." → "가나"). 없으면 None."""
    if not match:
        return None
    return match.group(1) or re.sub(r"[\s.]", "", match.group(2))


def _split_top_level(text, offset):
    """괄호 밖의 쉼표로 나눈다. [(chunk, start, end)] (line 기준 위치)."""
    parts, depth, begin = [], 0, 0
    for i, ch in enumerate(text):
        if ch in "([":
            depth += 1
        elif ch in ")]":
            depth = max(0, depth - 1)
        elif ch in ",，" and depth == 0:
            parts.append((text[begin:i], offset + begin, offset + i))
            begin = i + 1
    parts.append((text[begin:], offset + begin, offset + len(text)))
    return parts


def _sub_units(chunk):
    return [f"제{m.group(1)}{m.group(2)}" + (f"의{m.group(3)}" if m.group(3) else "")
            for m in SUB_UNIT_TOKEN.finditer(chunk)]


def _clean(chunk):
    """항·호·목, 대괄호 주석, 연속 표현을 지운 나머지. 법령명 판정에만 쓴다."""
    text = CURRENT_NOTE.sub(" ", BRACKET.sub(" ", SUB_UNIT_TOKEN.sub(" ", chunk)))
    text = re.sub(r"\s+", " ", text).strip()
    return CONTINUATION_WORDS.sub("", text).strip()


def _law_name(text):
    """정리된 구간 전체가 법령명이면 dict, 아니면 None."""
    m = LAW_NAME.match(DATE_TOKEN.sub("", text) if "(" in text else text)
    if not m:
        return None
    name = re.sub(r"\s+", " ", m.group("name")).strip()
    if not name or not re.search(r"[가-힣]", name) or len(compact(name)) < 2:
        return None
    paren = m.group("paren") or ""
    return {
        "law_name_raw": name,
        "law_key": compact(name),
        "old_version_explicit": bool(m.group("old")) or bool(OLD_PAREN.search(paren)),
        "addendum": bool(m.group("addendum")),
    }


def _same_law(text, previous):
    m = SAME_LAW.match(text)
    if not m:
        return None
    if previous is None:
        return "UNRESOLVED"
    law = dict(previous)
    if m.group("sub"):
        base = previous["law_name_raw"].split(" 시행")[0]
        law.update(law_name_raw=f"{base} {m.group('sub')}", law_key=compact(base) + m.group("sub"))
    law["addendum"] = bool(m.group("addendum"))
    return law


def _note_parens(segment):
    """조문을 포함한 최상위 괄호 구간 [(start, end)] (괄호 포함). 구법 표시 괄호는 조문이 없어 제외된다."""
    spans, depth, begin = [], 0, None
    for i, ch in enumerate(segment):
        if ch == "(":
            if depth == 0:
                begin = i
            depth += 1
        elif ch == ")" and depth:
            depth -= 1
            if depth == 0 and ARTICLE.search(segment, begin, i) and not OLD_PAREN.search(segment, begin, i):
                spans.append((begin, i + 1))
    return spans


def _parse_body(body, offset, issue, seg_index, context, initial_law=None, first_status=None):
    """한 구간의 조문 인용을 파싱한다. body는 line의 offset 위치에서 시작한다."""
    out = []
    law, law_status, last_article, pos = initial_law, None, None, 0

    def record(status, start, end, law_value=None, article=None, branch=None):
        item = {"issue": issue, "segment_index": seg_index, "char_start": start, "char_end": end,
                "law": law_value, "article": article, "branch": branch, "sub_units": [],
                "parse_status": status, "context": context}
        out.append(item)
        return item

    def leading_chunks(chunks):
        """마지막 법령명 후보 앞 구간: 앞 조문의 항·호·목, 조문 없는 법령명, 해석 못한 구간."""
        for chunk, start, end in chunks:
            if last_article is not None:
                last_article["sub_units"].extend(_sub_units(chunk))
            text = _clean(chunk)
            if not text:
                continue
            same = _same_law(text, law)
            named = None if same else _law_name(text)
            if ADDENDUM_ONLY.match(text) and law is not None:
                record("LAW_WITHOUT_ARTICLE", start, end, {**law, "addendum": True})
            elif same and same != "UNRESOLVED":
                record("LAW_WITHOUT_ARTICLE", start, end, same)
            elif named:
                record("LAW_WITHOUT_ARTICLE", start, end, named)
            elif re.search(r"[가-힣A-Za-z]", text):
                record("UNPARSED_FRAGMENT", start, end)

    inside, depth = set(), 0
    for i, ch in enumerate(body):
        if ch == "(":
            depth += 1
        elif ch == ")" and depth:
            depth -= 1
        elif depth:
            inside.add(i)
    for art in ARTICLE.finditer(body):
        if art.start() in inside:
            continue  # 구법 표시 괄호 안의 "법무부령 제n조로 개정" 등은 인용 조문이 아님
        chunks = _split_top_level(body[pos:art.start()], offset + pos)
        leading_chunks(chunks[:-1])
        tail = chunks[-1][0]
        if last_article is not None:
            last_article["sub_units"].extend(_sub_units(tail))
        text = _clean(tail)
        if not text:
            if law is not None and last_article is None and first_status:
                status = first_status
            elif law is not None:
                status = "CONTINUATION"
            elif law_status in ("LAW_NAME_UNPARSED", "NO_PRECEDING_LAW", "PRECEDING_LAW_UNRESOLVED"):
                status = "PRECEDING_LAW_UNRESOLVED"
            else:
                status = "NO_PRECEDING_LAW"
        elif ADDENDUM_ONLY.match(text):
            status = "CONTINUATION" if law is not None else "NO_PRECEDING_LAW"
            law = {**law, "addendum": True} if law is not None else None
        else:
            same = _same_law(text, law)
            named = None if same else _law_name(text)
            if same == "UNRESOLVED":
                law, status = None, "NO_PRECEDING_LAW"
            elif same:
                law, status = same, "EXPLICIT_SAME_LAW"
            elif named:
                law, status = named, "LAW_NAME_PARSED"
            else:
                law, status = None, "LAW_NAME_UNPARSED"
        law_status = status
        last_article = record(status, offset + art.start(), offset + art.end(),
                              law if status in RESOLVED_PARSE else None,
                              int(art.group(1)), int(art.group(2) or 0))
        pos = art.end()
    leading_chunks(_split_top_level(body[pos:], offset + pos))
    return out


def parse_article_citations(line):
    """참조조문 한 줄 → 인용 dict 목록 (확실하지 않은 인용도 미해소 상태로 남긴다).

    dict: issue, segment_index, char_start, char_end, law(dict|None), article, branch, sub_units,
          parse_status, context(MAIN | CURRENT_LAW_NOTE_IN_PARENTHESIS)
    괄호 안 현행 주석의 조문은 바깥 인용과 분리해 따로 파싱하고, 바깥 법령 문맥을 바꾸지 않는다.
    """
    out = []
    segments, cursor = [], 0
    for sep in SEGMENT_SEP.finditer(line):
        segments.append((cursor, sep.start()))
        cursor = sep.end()
    segments.append((cursor, len(line)))

    for seg_index, (seg_start, seg_end) in enumerate(segments):
        segment = line[seg_start:seg_end]
        issue, body_start = None, 0
        m = ISSUE.match(segment)
        if m:
            issue, body_start = issue_label(m), m.end()
        notes = [(a, b) for a, b in _note_parens(segment) if a >= body_start]
        masked = list(segment)
        for a, b in notes:
            masked[a:b] = " " * (b - a)
        main = _parse_body("".join(masked)[body_start:], seg_start + body_start, issue, seg_index, "MAIN")
        out.extend(main)
        for a, b in notes:
            before = [c for c in main if c["char_end"] <= seg_start + a and c["article"] is not None]
            outer = before[-1]["law"] if before else None
            interior = segment[a + 1:b - 1]
            lead = re.match(r"\s*현행\s*", interior)
            initial = {**outer, "old_version_explicit": False, "addendum": False} if (outer and lead) else None
            out.extend(_parse_body(interior, seg_start + a + 1, issue, seg_index,
                                   "CURRENT_LAW_NOTE_IN_PARENTHESIS", initial, "EXPLICIT_CURRENT_SAME_LAW"))
    for item in out:
        item["sub_units"] = sorted(set(item["sub_units"]), key=lambda u: (len(u), u))
    out.sort(key=lambda c: c["char_start"])
    return out


def corpus_index(law_records):
    laws, articles = {}, {}
    for r in law_records:
        key = compact(r["law_name"])
        laws.setdefault(key, {"law_id": r["law_id"], "law_name": r["law_name"],
                              "effective_from": r["effective_from"], "effective_status": r["effective_status"]})
        if r["record_type"] == "article" and r.get("article_code"):
            articles[(key, r["article_code"])] = r
    return laws, articles


def law_link_status(decision_date, citation, laws, articles):
    """(edition_status, link_status, corpus_article|None, reason)."""
    law, parse = citation["law"], citation["parse_status"]
    if parse not in RESOLVED_PARSE and parse != "LAW_WITHOUT_ARTICLE":
        return "NOT_EVALUATED_LAW_UNRESOLVED", "UNRESOLVED_PARSE", None, parse
    if citation["article"] is None:
        return "NOT_EVALUATED_NO_ARTICLE", "UNRESOLVED_ARTICLE", None, "ARTICLE_NOT_CITED"
    if law["law_key"] not in laws:
        return "LAW_NOT_IN_CORPUS", "UNRESOLVED_LAW", None, "PARSED_LAW_NOT_IN_CORPUS"
    edition = laws[law["law_key"]]
    if law["old_version_explicit"]:
        return "OLD_VERSION_EXPLICIT", "UNRESOLVED_EDITION", None, "OLD_VERSION_MARKER"
    if decision_date < edition["effective_from"]:
        return "APPLICABLE_EDITION_NOT_AVAILABLE", "UNRESOLVED_EDITION", None, "EDITION_EFFECTIVE_AFTER_DECISION"
    code = f"{citation['article']:04d}{citation['branch']:02d}"
    corpus = articles.get((law["law_key"], code))
    if law["addendum"]:
        return "ARTICLE_NOT_FOUND_IN_EDITION", "UNRESOLVED_ARTICLE", None, "ADDENDUM_NOT_ARTICLE_CODED"
    if corpus is None:
        return "ARTICLE_NOT_FOUND_IN_EDITION", "UNRESOLVED_ARTICLE", None, "ARTICLE_NOT_IN_EDITION"
    article_from = corpus.get("article_effective_from")
    if article_from and decision_date < article_from:
        # 법령 시행일 이후 판결이어도 조문 시행일이 판결 이후면 적용 판본으로 보지 않는다
        return "APPLICABLE_EDITION_NOT_AVAILABLE", "UNRESOLVED_EDITION", None, "ARTICLE_EFFECTIVE_AFTER_DECISION"
    return "APPLICABLE_EDITION_UNVERIFIED", "CANDIDATE", corpus, "SAME_NUMBER_IN_CURRENT_EDITION"


def _link_key(serial, c):
    """같은 의미의 인용만 합친다: 쟁점·법령·구법 여부·부칙 여부·조문·가지번호.

    법령명이 미해소이거나 조문이 없는 인용은 합치지 않고 위치별로 남긴다.
    """
    law = c["law"]
    if c["parse_status"] in RESOLVED_PARSE:
        return ("resolved", serial, c["issue"], c["context"], law["law_key"], law["old_version_explicit"],
                law["addendum"], c["article"], c["branch"])
    return ("unresolved", serial, c["line_index"], c["segment_index"], c["char_start"], c["parse_status"])


def build_law_links(precedents, master_ids, law_records, legal_run, law_file):
    laws, articles = corpus_index(law_records)
    links, lineage = [], []
    for p in precedents:
        serial = p["precedent_serial_number"]
        grouped = {}
        for line_index, line in enumerate(p["reference_articles_lines"]):
            for c in parse_article_citations(line):
                c["line_index"] = line_index
                grouped.setdefault(_link_key(serial, c), []).append(c)
        for key, cites in grouped.items():
            first = cites[0]
            law = first["law"]
            edition, status, corpus, reason = law_link_status(p["decision_date"], first, laws, articles)
            hid = make_hid("precedent_law_link", *key)
            edition_info = laws.get(law["law_key"]) if law else None
            article = first["article"]
            links.append({
                "handled_record_id": hid,
                "precedent_handled_record_id": master_ids[serial],
                "precedent_record_id": p["record_id"],
                "precedent_serial_number": serial,
                "decision_date": p["decision_date"],
                "issue_number": first["issue"],
                "citation_line_index": first["line_index"],
                "citation_segment_index": first["segment_index"],
                "citation_count": len(cites),
                # 세부 인용 위치와 근거 (원문은 복제하지 않고 줄·구간·위치만 남긴다)
                "citation_locations": [
                    {"line_index": c["line_index"], "segment_index": c["segment_index"],
                     "char_start": c["char_start"], "char_end": c["char_end"],
                     "parse_status": c["parse_status"], "sub_units": c["sub_units"]}
                    for c in cites
                ],
                "sub_unit_refs": sorted({u for c in cites for u in c["sub_units"]}, key=lambda u: (len(u), u)),
                "citation_parse_status": first["parse_status"],
                "citation_context": first["context"],
                "law_name_raw": law["law_name_raw"] if law else None,
                "law_key": law["law_key"] if law else None,
                "law_name_parse_status": "PARSED" if law else first["parse_status"],
                "article_number": article,
                "article_branch_number": first["branch"],
                "article_code": f"{article:04d}{first['branch']:02d}" if article is not None else None,
                "addendum_reference": bool(law and law["addendum"]),
                "old_version_explicit": bool(law and law["old_version_explicit"]),
                "law_name_match_status": ("MATCHED_IN_CORPUS" if edition_info else
                                          "NOT_IN_CORPUS" if law else "NOT_EVALUATED_LAW_UNRESOLVED"),
                "corpus_law_id": edition_info["law_id"] if edition_info else None,
                "corpus_edition_effective_from": edition_info["effective_from"] if edition_info else None,
                "edition_status": edition,
                "edition_status_reason": reason,
                "article_match_status": (
                    "MATCHED_IN_CURRENT_CORPUS" if corpus else
                    "NOT_FOUND_IN_CURRENT_CORPUS" if edition == "ARTICLE_NOT_FOUND_IN_EDITION" else
                    "NOT_EVALUATED"
                ),
                # 현재 말뭉치 판본의 같은 번호 조문(참고용). 판결 당시 적용 판본이 아니다.
                "current_corpus_article_record_id": corpus["handled_record_id"] if corpus else None,
                "current_corpus_article_effective_from": corpus.get("article_effective_from") if corpus else None,
                "applied_edition_record_id": None,
                "applied_edition_status": "UNCONFIRMABLE_NO_HISTORICAL_CORPUS",
                "legal_basis_verified": False,
                "link_status": status,
                "upstream_dataset_id": "legal_rag",
                "upstream_run_id": legal_run,
                "source_locator": f"{p['source_locator']}::reference_articles_lines[{first['line_index']}]",
                "review_status": "PENDING_REVIEW",
                **inherit(p),
            })
            lineage.append((hid, "precedent_records", p["record_id"], "CITATION_SOURCE"))
            if corpus:
                lineage.append((hid, law_file, corpus["handled_record_id"], "CURRENT_CORPUS_ARTICLE_REFERENCE"))
    links.sort(key=lambda r: (r["precedent_serial_number"], r["citation_line_index"], r["citation_segment_index"],
                              r["citation_locations"][0]["char_start"], r["handled_record_id"]))
    return links, lineage


# ---------------------------------------------------------------- 참조판례

def precedent_index(precedents):
    index = defaultdict(list)
    for p in precedents:
        for number in p["case_number_parts"] or [p["case_number_raw"]]:
            index[(p["decision_date"], compact(number))].append(p)
    return index


def parse_reference_line(line):
    """참조판례 한 줄 → [(court|None, inherited, iso_date|None, number, kind)], 실패 번호 목록."""
    found, covered, court = [], [], None
    for m in REFERENCE.finditer(line):
        inherited = False
        if m.group("court"):
            court = m.group("court")
        elif court:
            inherited = True
        try:
            iso = date(int(m.group("y")), int(m.group("m")), int(m.group("d"))).isoformat()
        except ValueError:
            iso = None
        kind = re.sub(r"\s+", " ", m.group("kind")) if m.group("kind") else None
        for number in CASE_NUMBER.findall(m.group("nums")):
            found.append((court, inherited, iso, compact(number), kind))
        covered.append(m.span("nums"))
    failed = [compact(n.group()) for n in CASE_NUMBER.finditer(line)
              if not any(a <= n.start() < b for a, b in covered)]
    return found, failed


def resolve_reference(citing, court, iso, number, index):
    if iso is None:
        return "PARSE_FAILED", None, 0
    candidates = index.get((iso, number), [])
    if not candidates:
        return "EXTERNAL_UNRESOLVED", None, 0
    if not court:
        return "COURT_MISSING_UNRESOLVED", None, len(candidates)
    same_court = [c for c in candidates if compact(c["court_name_raw"]) == compact(court)]
    if not same_court:
        return "COURT_MISMATCH_UNRESOLVED", None, len(candidates)
    if len(same_court) > 1:
        return "INTERNAL_AMBIGUOUS", None, len(same_court)
    target = same_court[0]
    status = "SELF_REFERENCE" if target["record_id"] == citing["record_id"] else "INTERNAL_MATCHED"
    return status, target, 1


def build_reference_links(precedents, master_ids):
    index = precedent_index(precedents)
    links, lineage = [], []
    for p in precedents:
        serial = p["precedent_serial_number"]
        for line_index, line in enumerate(p["reference_precedents_lines"]):
            issue = ISSUE.match(line)
            parsed, failed = parse_reference_line(line)
            rows = [(c, inh, iso, num, kind, None) for c, inh, iso, num, kind in parsed]
            rows += [(None, False, None, num, None, "NO_DATE_OR_COURT_PATTERN") for num in failed]
            for item_index, (court, inherited, iso, number, kind, fail_reason) in enumerate(rows):
                if fail_reason:
                    status, target, count = "PARSE_FAILED", None, 0
                else:
                    status, target, count = resolve_reference(p, court, iso, number, index)
                hid = make_hid("precedent_reference_link", serial, line_index, item_index, number)
                links.append({
                    "handled_record_id": hid,
                    "citing_precedent_handled_record_id": master_ids[serial],
                    "citing_precedent_record_id": p["record_id"],
                    "citing_precedent_serial_number": serial,
                    "issue_number": issue_label(issue),
                    "citation_line_index": line_index,
                    "citation_item_index": item_index,
                    "cited_court_name_raw": court,
                    "cited_court_name_compare": compact(court),
                    "cited_court_inherited_in_line": inherited,
                    "cited_decision_date": iso,
                    "cited_case_number_compare": number,
                    "cited_decision_kind": kind,
                    "parse_failure_reason": fail_reason,
                    "match_rule": "COURT_AND_DECISION_DATE_AND_CASE_NUMBER",
                    "resolution_status": status,
                    "candidate_count": count,
                    "cited_precedent_handled_record_id": (
                        master_ids[target["precedent_serial_number"]] if target else None
                    ),
                    "link_status": "CANDIDATE" if status == "INTERNAL_MATCHED" else "UNRESOLVED",
                    "source_locator": f"{p['source_locator']}::reference_precedents_lines[{line_index}]",
                    "review_status": "PENDING_REVIEW",
                    **inherit(p),
                })
                lineage.append((hid, "precedent_records", p["record_id"], "CITATION_SOURCE"))
                if target and status == "INTERNAL_MATCHED":
                    lineage.append((hid, "precedent_records", target["record_id"], "CITED_PRECEDENT"))
    links.sort(key=lambda r: (r["citing_precedent_serial_number"], r["citation_line_index"], r["citation_item_index"]))
    return links, lineage


# ---------------------------------------------------------------- 판례 마스터

def master_ids_for(precedents):
    serials = [p["precedent_serial_number"] for p in precedents]
    if len(serials) != len(set(serials)):
        raise ValueError("precedent_serial_number 중복")
    return {s: make_hid("precedent", s) for s in serials}


def contains_any(text, terms):
    return sorted({t for t in terms if isinstance(text, str) and t in text})


def build_master(precedents, sections, master_ids, law_links, risk_links, cfg):
    scope = cfg["precedent_scope"]
    labels = cfg["section_labels"]
    primary = set(scope["primary_law_keys"])

    by_parent = defaultdict(dict)
    for s in sorted(sections, key=lambda s: (s["precedent_record_id"], s["section_order"])):
        if s["section_label"] in (labels["order"], labels["reason"]):
            by_parent[s["precedent_record_id"]].setdefault(s["section_label"], s["record_id"])

    cites_primary = {r["precedent_serial_number"] for r in law_links if r["law_key"] in primary}
    risk_by_serial = defaultdict(set)
    for r in risk_links:
        risk_by_serial[r["precedent_serial_number"]].add(r["risk_type_id"])

    number_counts = Counter(compact(p["case_number_raw"]) for p in precedents)

    rows, lineage = [], []
    for p in precedents:
        serial = p["precedent_serial_number"]
        text = " ".join(p[f] for f in TEXT_FIELDS if p.get(f))
        lease_terms = contains_any(text, scope["lease_terms"])
        fraud_terms = contains_any(text, scope["fraud_terms"])
        risks = sorted(risk_by_serial.get(serial, ()))
        signals = []
        if serial in cites_primary:
            signals.append("CITES_HOUSING_LEASE_ACT")
        if p.get("holding_text") or p.get("summary_text"):
            signals.append("HAS_HOLDING_OR_SUMMARY")
        if lease_terms:
            signals.append("LEASE_TERMS")
        if p["case_type_name"] == scope["civil_case_type"]:
            signals.append("CIVIL_CASE")
        if risks:
            signals.append("RISK_TYPE_CANDIDATE")

        if "CITES_HOUSING_LEASE_ACT" in signals and risks:
            fit = "IN_SCOPE_CANDIDATE"
        elif "CITES_HOUSING_LEASE_ACT" in signals or lease_terms:
            fit = "NEEDS_REVIEW"
        elif risks:
            fit = "LOW_RELEVANCE"
        else:
            fit = "OUT_OF_SCOPE_CANDIDATE"

        sec = by_parent.get(p["record_id"], {})
        hid = master_ids[serial]
        rows.append({
            "handled_record_id": hid,
            "precedent_record_id": p["record_id"],
            "precedent_serial_number": serial,
            "source_dataset_id": p["source_dataset_id"],
            "source_locator": p["source_locator"],
            "evidence_type": "PRECEDENT",
            "case_number_raw": p["case_number_raw"],
            "case_number_parts": p["case_number_parts"],
            "case_number_collision_count": number_counts[compact(p["case_number_raw"])] - 1,
            "case_name": p["case_name"],
            "court_name_raw": p["court_name_raw"],
            "court_name_compare": compact(p["court_name_raw"]),
            "court_name_standardization_status": p["court_name_standardization_status"],
            "court_type_code": p["court_type_code"],
            "decision_date": p["decision_date"],
            "case_type_name": p["case_type_name"],
            "judgment_type": p["judgment_type"],
            "data_source_name": p["data_source_name"],
            "has_holding_text": bool(p.get("holding_text")),
            "has_summary_text": bool(p.get("summary_text")),
            "reference_article_line_count": len(p["reference_articles_lines"]),
            "reference_precedent_line_count": len(p["reference_precedents_lines"]),
            "order_section_record_id": sec.get(labels["order"]),
            "reason_section_record_id": sec.get(labels["reason"]),
            "text_status": "REFERENCE_ONLY_NOT_COPIED",
            "factual_background": None,
            "factual_background_status": NOT_PROVIDED,
            "court_reasoning": None,
            "court_reasoning_status": NOT_PROVIDED,
            "scope_signals": signals,
            "scope_fit_status": fit,
            "lease_terms_matched": lease_terms,
            "fraud_term_present": bool(fraud_terms),
            "fraud_label_status": "NOT_LABELED_CANDIDATE_ONLY",
            "risk_type_candidate_ids": risks,
            "evidence_use_status": "PENDING_REVIEW",
            "legal_basis_verified": False,
            **inherit(p),
        })
        lineage.append((hid, "precedent_records", p["record_id"], "SOURCE_RECORD"))
        for label in (labels["order"], labels["reason"]):
            if sec.get(label):
                lineage.append((hid, "precedent_text_sections", sec[label], "SECTION_REFERENCE"))
    rows.sort(key=lambda r: r["precedent_serial_number"])
    return rows, lineage
