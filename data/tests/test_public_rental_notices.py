"""공공임대 모집공고 수집·전처리·핸들링을 가상 응답으로 확인한다. 실제 API는 부르지 않는다."""

import json

import pytest
import requests

from data.collection import collect_public_rental_notices as collector
from data.common.manifest import read_json
from data.common.validation import read_records
from data.handling.policy import handle_public_rental_notices as handler
from data.handling.policy import run_public_rental_handling as runner
from data.preprocessing import preprocess_public_rental_notices as preprocessing

KEY = "TEST+KEY/abc=="


def item(notice, house, sido="서울특별시", **extra):
    return {
        "pblancId": notice, "houseSn": house, "pblancNm": f"가상 공고 {notice}", "sttusNm": "접수중",
        "suplyInsttNm": "가상공사", "suplyTyNm": "행복주택", "houseTyNm": "아파트",
        "rcritPblancDe": "20261201", "beginDe": "20261210", "endDe": "20261220", "przwnerPresnatnDe": "20270115",
        "hsmpNm": f"단지{house}", "brtcNm": sido, "signguNm": "가상구", "fullAdres": f"{sido} 가상구 {house}",
        "pnu": "1111010100100010000", "sumSuplyCo": "30", "rentGtn": "10,000,000", "mtRntchrg": "150000",
        "refrnc": "1600-0000", "url": f"https://example.com/{notice}", "pcUrl": f"https://myhome.example/{notice}",
        **extra,
    }


ITEMS = [
    item("A", "1"), item("A", "2"), item("A", "3", sido="경기도"),       # 서울 단지 2곳 + 경기 1곳
    item("B", "1", sido="부산광역시"),                                     # 서울 밖 공고
    item("C", "1", url=None, pcUrl=None),                                 # 공고 주소 없음
    item("D", "1", refrnc="담당 010-1234-5678"), item("D", "1", refrnc="담당 010-1234-5678"),  # 똑같은 행 2번
    {**item("E", "1"), "pblancId": None},                                 # 공고 ID 없음
]


class Response:
    def __init__(self, status=200, payload=None, text=""):
        self.status_code, self.ok, self._payload, self.text = status, status < 400, payload, text

    def json(self):
        if self._payload is None:
            raise ValueError("not json")
        return self._payload


def ok(items, total, code="00"):
    return Response(payload={"response": {"header": {"resultCode": code}, "body": {"item": items, "totalCount": total}}})


def snapshot(root, items=ITEMS):
    return collector.save(items, len(items), 1, {}, KEY, root=root)


def test_payload_errors_never_show_the_key():
    assert collector.parse_payload(ok({"pblancId": "A"}, 1)) == ([{"pblancId": "A"}], 1)
    assert collector.parse_payload(ok([], 0, code="03")) == ([], 0)
    with pytest.raises(collector.RetryableError):
        collector.parse_payload(Response(500))
    xml = f"<returnAuthMsg>SERVICE_KEY_IS_NOT_REGISTERED_ERROR</returnAuthMsg><key>{KEY}</key>"
    with pytest.raises(collector.CollectionError) as error:
        collector.parse_payload(Response(401, text=xml))
    assert "SERVICE_KEY_IS_NOT_REGISTERED_ERROR" in str(error.value) and KEY not in str(error.value)


def test_network_error_is_retried_without_printing_the_address(capsys):
    class Session:
        calls = 0

        def get(self, url, params, timeout):
            self.calls += 1
            raise requests.ConnectionError(f"{url}?serviceKey={params['serviceKey']}")

    session = Session()
    with pytest.raises(collector.CollectionError) as error:
        collector.fetch_page(session, KEY, {}, 1, sleep=lambda _: None)
    assert session.calls == collector.MAX_RETRIES
    assert KEY not in str(error.value) + capsys.readouterr().out


def test_collect_reads_every_page():
    pages = [ok([{"pblancId": str(i)} for i in range(100)], 150), ok([{"pblancId": "x"}] * 50, 150)]

    class Session:
        def get(self, url, params, timeout):
            return pages[params["pageNo"] - 1]

    items, total, count = collector.collect(Session(), KEY, {}, sleep=lambda _: None)
    assert (len(items), total, count) == (150, 150, 2)


def test_save_keeps_every_run_and_skips_unchanged(tmp_path):
    first = snapshot(tmp_path)
    assert first is not None and KEY not in first.read_text(encoding="utf-8")
    assert snapshot(tmp_path) is None  # 같은 내용은 새 파일을 만들지 않는다
    second = snapshot(tmp_path, ITEMS[:3])
    base = tmp_path / collector.RAW_DIR
    assert second != first and first.exists()
    assert read_json(base / "latest_success.json")["run_id"] == second.parent.name


def test_preprocessing_counts_every_row_and_masks_phone(tmp_path):
    snapshot(tmp_path)
    report = preprocessing.run(tmp_path)
    assert report["counts"] == {"input": 8, "ACCEPTED": 4, "OUT_OF_SCOPE": 2, "DUPLICATE": 1, "REJECTED": 1}
    rows = read_records(tmp_path / preprocessing.CLEANED)
    d = next(r for r in rows if r["notice_id"] == "D")
    assert "010" not in d["inquiry"] and report["personal_info_masked"] == {"inquiry": 1}
    assert d["min_deposit"] == 10_000_000 and str(d["application_end_date"]) == "2026-12-20"


def test_conflicting_rows_are_all_set_aside():
    kept, rejected = preprocessing.classify([item("A", "1"), item("A", "1", pblancNm="다른 이름")])
    assert kept == [] and [r["reason"] for r in rejected] == ["CONFLICT:source_key"] * 2


def test_notice_and_complex_tables_are_split(tmp_path):
    snapshot(tmp_path)
    preprocessing.run(tmp_path)
    outputs, excluded = handler.build(read_records(tmp_path / preprocessing.CLEANED))
    notices = {row["notice_id"]: row for row in outputs[handler.NOTICES]}
    assert set(notices) == {"A", "D"} and notices["A"]["supply_line_count"] == 2
    assert [(r["notice_id"], r["complex_no"]) for r in outputs[handler.SUPPLIES]] == [("A", "1"), ("A", "2"), ("D", "1")]
    assert {(r["notice_id"], r["disposition"], r["reason"]) for r in excluded} == {
        ("A", "OUT_OF_SCOPE", "서울 밖 공급"), ("B", "OUT_OF_SCOPE", "서울 밖 공급"),
        ("C", "PENDING_REVIEW", "공고 주소 없음")}
    assert notices["A"]["eligibility_text"] is None and notices["A"]["region_code"] == "11"


def test_notice_values_that_differ_by_complex_are_not_guessed(tmp_path):
    snapshot(tmp_path, [item("A", "1"), item("A", "2", endDe="20261231")])
    preprocessing.run(tmp_path)
    outputs, excluded = handler.build(read_records(tmp_path / preprocessing.CLEANED))
    assert outputs[handler.NOTICES] == [] and {r["reason"] for r in excluded} == {
        "공급 줄마다 공고 값이 다름: application_end_date"}


def area(notice, sigungu, count, **extra):
    """2026-12-21 첫 수집 모양: 매입·전세임대는 단지 번호 0으로 시군구마다 한 줄, 시군구가 빈 줄도 여러 개."""
    fields = {"signguNm": sigungu, "sumSuplyCo": count, "hsmpNm": "", "fullAdres": "", "pnu": "", "rentGtn": 0,
              "mtRntchrg": 0, "suplyTyNm": "매입임대", "houseTyNm": "다가구주택",
              "pcUrl": f"https://myhome.example/{notice}"}
    return item(notice, 0, **(fields | extra))


def test_area_supply_lines_without_complex_number_are_kept(tmp_path):
    rows = [area("M", "강동구", 20), area("M", "은평구", 90), area("M", "", 10), area("M", "", 15),
            area("J", "", 0, suplyTyNm="전세임대", suplyHoCo="7,000호\r\n* 추가 공급 가능"),
            item("H", 1, pcUrl="https://myhome.example/H?houseSn=1"), item("H", 2, pcUrl="https://myhome.example/H?houseSn=2"),
            item("X", 1, sido="전남광주통합특별시")]
    snapshot(tmp_path, rows)
    report = preprocessing.run(tmp_path)
    assert report["counts"] == {"input": 8, "ACCEPTED": 7, "OUT_OF_SCOPE": 1} and report["quality_flags"] == {}
    outputs, excluded = handler.build(read_records(tmp_path / preprocessing.CLEANED))
    supplies = {(r["notice_id"], r["complex_no"]): r for r in outputs[handler.SUPPLIES]}
    assert sorted(k for k in supplies if k[0] == "M")[:2] == [("M", "0:강동구"), ("M", "0:은평구")]
    assert len([k for k in supplies if k[0] == "M" and k[1].startswith("0:전체:")]) == 2  # 빈 시군구 두 줄은 해시로 구분
    assert supplies[("M", "0:강동구")]["deposit_won"] is None and supplies[("M", "0:강동구")]["amount_basis"] == "NOT_PROVIDED"
    jeonse = supplies[("J", "0:전체")]
    assert jeonse["jeonse_lease_supply_count"] == 7000 and jeonse["jeonse_lease_supply_note"] == "* 추가 공급 가능"
    assert supplies[("H", "2")]["myhome_url"].endswith("houseSn=2")  # 단지마다 다른 마이홈 주소는 공급 표에
    assert supplies[("H", "1")]["amount_basis"] == "SOURCE_LISTED"
    assert [r["reason"] for r in excluded] == ["서울 밖 공급"]


def test_pipeline_rerun_is_identical_and_waits_for_approval(tmp_path):
    snapshot(tmp_path)
    first, counts = runner.execute("tester", root=tmp_path)
    assert first["status"] == "PENDING_APPROVAL"
    assert counts["output_rows"] == {handler.NOTICES: 2, handler.SUPPLIES: 3}
    second, _ = runner.execute("tester", root=tmp_path, previous=first["run_id"])
    folder = tmp_path / "validation" / handler.DATASET / "handling"
    report = read_json(folder / "runs" / second["run_id"] / "validation_report.json")
    assert report["reproducibility"] == "PASS" and report["status"] == "WARNING"
    approvals = read_json(folder / "service_eligibility.json")["approvals"]
    assert {a["eligibility_status"] for a in approvals} == {"PENDING"} and len(approvals) == 2
    text = json.dumps(read_json(folder / "runs" / second["run_id"] / "manifest.json"), ensure_ascii=False)
    assert KEY not in text and "C:\\Users" not in text


def test_changed_input_cannot_claim_reproducibility(tmp_path):
    snapshot(tmp_path)
    first, _ = runner.execute("tester", root=tmp_path)
    snapshot(tmp_path, ITEMS[:3])
    with pytest.raises(ValueError, match="입력이 다릅니다"):
        runner.execute("tester", root=tmp_path, previous=first["run_id"])
