"""collect_law_prevention_cases.py 단위 테스트.

네트워크 없이 가짜 세션과 가짜 응답으로 실행한다.
실제 인증값, 실제 원천 데이터, 전체 판례 데이터셋은 사용하지 않는다.
"""

import copy
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock
from urllib.parse import quote

import requests

from data.collection import collect_law_prevention_cases as collector
from data.common.manifest import sha256_file, verify_files

FAKE_OC = "FAKEOC9876"
FAKE_KEY = "fake+Key/With=Chars=="
FAKE_ENV = {"LAW_API_OC": FAKE_OC, "PUBLIC_DATA_API_KEY": FAKE_KEY}

LIST_PARAMS = {
    "list_url": "https://www.law.go.kr/DRF/lawSearch.do",
    "detail_url": "https://www.law.go.kr/DRF/lawService.do",
    "target": "prec",
    "search": 1,
    "JO": "주택임대차보호법",
    "datSrcNm": "대법원",
    "display": 2,
    "request_interval_sec": 0.5,
}


# =========================
# 가짜 응답 도구
# =========================

class FakeResponse:
    def __init__(self, payload=None, status=200,
                 content_type="application/json;charset=UTF-8", headers=None):
        self.payload = payload
        self.status_code = status
        self.headers = {"Content-Type": content_type, **(headers or {})}

    def raise_for_status(self):
        if self.status_code >= 400:
            raise requests.HTTPError(
                f"{self.status_code} Error for url: /DRF/lawSearch.do?OC={FAKE_OC}",
                response=self,
            )

    def json(self):
        if isinstance(self.payload, Exception):
            raise ValueError("not json")
        return copy.deepcopy(self.payload)


class FakeSession:
    def __init__(self, handler):
        self.handler = handler
        self.calls = []

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def get(self, url, params=None, timeout=None):
        self.calls.append((url, dict(params or {})))
        result = self.handler(url, dict(params or {}))

        if isinstance(result, Exception):
            raise result

        return result if isinstance(result, FakeResponse) else FakeResponse(result)


def prec_item(prec_id):
    return {
        "id": "1",
        "판례일련번호": str(prec_id),
        "사건명": f"사건 {prec_id}",
        "데이터출처명": "대법원",
        "판례상세링크": f"/DRF/lawService.do?OC={FAKE_OC}&target=prec&ID={prec_id}&type=HTML&mobileYn=",
    }


def prec_page(total, page, ids):
    root = {"target": "prec", "section": "", "totalCnt": str(total), "page": str(page)}

    if ids:
        root["prec"] = [prec_item(i) for i in ids] if len(ids) > 1 else prec_item(ids[0])

    return {"PrecSearch": root}


def prec_detail(prec_id, **override):
    body = {
        "판례정보일련번호": str(prec_id),
        "사건명": f"사건 {prec_id}",
        "사건번호": f"2020다{prec_id}",
        "선고일자": "20200101",
        "법원명": "대법원",
        "판례내용": "본문",
        "판시사항": "",
        "판결요지": "",
        "참조조문": "",
        "참조판례": "",
    }
    body.update(override)
    return {"PrecService": body}


def go_kr(items, total=None, code="00", msg="정상입니다.", rows=100, page=1):
    return {
        "response": {
            "header": {"resultCode": code, "resultMsg": msg},
            "body": {
                "items": {"item": items},
                "numOfRows": rows,
                "pageNo": page,
                "totalCount": len(items) if total is None else total,
            },
        }
    }


def go_kr_error(code="30", msg="SERVICE_KEY_IS_NOT_REGISTERED_ERROR"):
    return {"response": {"header": {"resultCode": code, "resultMsg": msg}, "body": None}}


def prec_handler(ids, detail_overrides=None):
    """목록은 ids 한 페이지(display=100), 본문은 detail_overrides로 실패·변경 주입."""
    overrides = detail_overrides if detail_overrides is not None else {}

    def handler(url, params):
        if url.endswith("lawSearch.do"):
            return prec_page(len(ids), params["page"], ids)

        prec_id = params["ID"]

        if prec_id in overrides:
            value = overrides[prec_id]
            return value(prec_id) if callable(value) else value

        return prec_detail(prec_id)

    return handler


def lifelaw_handler(bad_prec_seq=None, error_seq=None):
    def handler(url, params):
        seq = str(params.get("csmSeq"))

        if seq == error_seq:
            return go_kr_error("99", f"error with serviceKey={FAKE_KEY}")

        if "RuleAreaClassList" in url:
            return go_kr([{"seq": n, "linkUrl": f"https://x?serviceKey={FAKE_KEY}"} for n in range(3)], rows=3)

        if "RuleSummaryItem" in url:
            return go_kr([{"title": "개요"}], page=params["pageNo"])

        if "SuperMePrecedentList" in url:
            count = 2
            precs = [{"precSeq": n} for n in range(count)]
            if seq == bad_prec_seq:
                precs = precs[:1]
            return go_kr([{
                "LifeSuperMePrecedentPrecListItem": precs,
                "LifeSuperMePrecedentPrecLkListItem": [],
                "lifeSuperMePrecedentPrecListCount": count,
                "lifeSuperMePrecedentPrecLkListCount": 0,
            }], total=count)

        raise AssertionError(url)

    return handler


def detail_calls(session):
    return [p["ID"] for url, p in session.calls if url.endswith("lawService.do")]


class CollectorTestCase(unittest.TestCase):
    def setUp(self):
        self.sleep = mock.patch.object(collector.time, "sleep").start()
        self.print = mock.patch("builtins.print").start()
        patches = [
            mock.patch.dict(os.environ, FAKE_ENV),
            mock.patch.object(collector, "git_commit", return_value=None),
        ]
        for patcher in patches:
            patcher.start()
        self.addCleanup(mock.patch.stopall)

        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.out = Path(tmp.name)

    def latest_manifest(self, sub):
        paths = list((self.out / sub / "runs").glob("*/manifest.json"))

        if not paths:
            return None

        path = max(paths, key=lambda p: p.stat().st_mtime_ns)
        return json.loads(path.read_text(encoding="utf-8"))

    def pointer(self, sub):
        path = self.out / sub / "latest_success.json"
        return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None

    def run_dir(self, sub, manifest):
        return self.out / sub / "runs" / manifest["run_id"]

    def snapshot(self, sub, manifest):
        """manifest가 가리키는 파일의 실제 내용 (경로 -> bytes)."""
        base = self.out / sub
        return {f["path"]: (base / f["path"]).read_bytes() for f in manifest["files"]}


# =========================
# 1. 인증값 누락
# =========================

class MissingKeyTest(CollectorTestCase):
    def test_missing_key_fails_before_api_call(self):
        for command, env in (
            ("prec", {"LAW_API_OC": "", "PUBLIC_DATA_API_KEY": FAKE_KEY}),
            ("lifelaw", {"LAW_API_OC": FAKE_OC, "PUBLIC_DATA_API_KEY": ""}),
            ("qa", {"LAW_API_OC": FAKE_OC, "PUBLIC_DATA_API_KEY": "  "}),
            ("check", {"LAW_API_OC": "", "PUBLIC_DATA_API_KEY": ""}),
        ):
            with self.subTest(command=command), \
                    mock.patch.dict(os.environ, env), \
                    mock.patch.object(collector, "load_dotenv"), \
                    mock.patch.object(collector.requests, "Session") as session_cls:
                code = collector.main([command, "--output-dir", str(self.out)])

                self.assertEqual(code, 1)
                session_cls.assert_not_called()

        self.assertEqual(list(self.out.iterdir()), [])


# =========================
# 2. HTTP 200 API 오류 본문 감지 및 제한적 재시도, HTTP 429
# =========================

class RetryTest(CollectorTestCase):
    def test_api_error_body_retried_limited_times(self):
        session = FakeSession(lambda url, params: go_kr_error())

        with self.assertRaises(collector.ApiError) as ctx:
            collector.request_json(session, "https://x", {"serviceKey": FAKE_KEY},
                                   collector.check_data_go_kr, [FAKE_KEY], 0)

        self.assertEqual(len(session.calls), collector.MAX_RETRIES)
        self.assertIn("resultCode=30", str(ctx.exception))
        self.assertNotIn(FAKE_KEY, str(ctx.exception))

    def test_recovers_after_transient_error(self):
        responses = [go_kr_error("22", "LIMITED"), requests.ConnectionError(f"url?OC={FAKE_OC}"), go_kr([{"a": 1}])]
        session = FakeSession(lambda url, params: responses.pop(0))

        payload = collector.request_json(session, "https://x", {}, collector.check_data_go_kr, [FAKE_OC], 0)

        self.assertEqual(len(session.calls), 3)
        self.assertEqual(payload["response"]["header"]["resultCode"], "00")

    def test_prec_error_body_without_expected_key(self):
        session = FakeSession(lambda url, params: {"result": "사용자 정보 검증에 실패하였습니다."})

        with self.assertRaises(collector.ApiError):
            collector.request_json(session, "https://x", {}, collector.check_prec_list, [], 0)

        self.assertEqual(len(session.calls), collector.MAX_RETRIES)

    def test_http_4xx_not_retried_5xx_retried(self):
        session = FakeSession(lambda url, params: FakeResponse({}, status=401))
        with self.assertRaises(collector.ApiError):
            collector.request_json(session, "https://x", {}, collector.check_prec_list, [], 0)
        self.assertEqual(len(session.calls), 1)

        session = FakeSession(lambda url, params: FakeResponse({}, status=503))
        with self.assertRaises(collector.ApiError):
            collector.request_json(session, "https://x", {}, collector.check_prec_list, [], 0)
        self.assertEqual(len(session.calls), collector.MAX_RETRIES)

    def test_non_json_and_html_detected(self):
        for response in (
            FakeResponse(ValueError(), content_type="application/xml"),
            FakeResponse({"PrecSearch": {"totalCnt": "0"}}, content_type="text/html"),
        ):
            session = FakeSession(lambda url, params, r=response: r)
            with self.assertRaises(collector.ApiError):
                collector.request_json(session, "https://x", {}, collector.check_prec_list, [], 0)

    def test_429_retry_after_within_limit_is_used(self):
        ok = prec_page(0, 1, [])
        responses = [FakeResponse({}, status=429, headers={"Retry-After": "5"}), FakeResponse(ok)]
        session = FakeSession(lambda url, params: responses.pop(0))

        collector.request_json(session, "https://x", {}, collector.check_prec_list, [], 0)

        self.assertEqual(len(session.calls), 2)
        self.assertIn(mock.call(5.0), self.sleep.call_args_list)

    def test_429_retry_after_over_limit_stops(self):
        over = str(collector.MAX_RETRY_AFTER_SEC + 1)
        session = FakeSession(lambda url, params: FakeResponse({}, status=429, headers={"Retry-After": over}))

        with self.assertRaises(collector.ApiError) as ctx:
            collector.request_json(session, "https://x", {}, collector.check_prec_list, [], 0)

        self.assertEqual(len(session.calls), 1)
        self.assertIn("Retry-After", str(ctx.exception))

    def test_429_invalid_retry_after_uses_backoff_and_limit(self):
        session = FakeSession(lambda url, params: FakeResponse({}, status=429, headers={"Retry-After": "soon"}))

        with self.assertRaises(collector.ApiError):
            collector.request_json(session, "https://x", {}, collector.check_prec_list, [], 0)

        self.assertEqual(len(session.calls), collector.MAX_RETRIES)
        self.assertIn(mock.call(1), self.sleep.call_args_list)

    def test_parse_retry_after(self):
        self.assertEqual(collector.parse_retry_after("7"), 7.0)
        self.assertIsNone(collector.parse_retry_after(None))
        self.assertIsNone(collector.parse_retry_after("-3"))
        self.assertIsNone(collector.parse_retry_after("not a date"))
        self.assertEqual(collector.parse_retry_after("Wed, 21 Oct 2015 07:28:00 GMT"), 0.0)


# =========================
# 3. 페이지네이션 건수 대조 및 중복 방지
# =========================

class PaginationTest(CollectorTestCase):
    def fetch(self, pages_by_number):
        session = FakeSession(lambda url, params: pages_by_number[params["page"]])
        pages = []
        result = collector.fetch_prec_list(session, LIST_PARAMS, FAKE_OC, [FAKE_OC], pages)
        return result, session, pages

    def test_request_keeps_legacy_conditions(self):
        result, session, pages = self.fetch({1: prec_page(3, 1, [11, 12]), 2: prec_page(3, 2, [13])})

        self.assertEqual(result["ids"], ["11", "12", "13"])
        self.assertEqual(len(pages), 2)
        params = session.calls[0][1]
        self.assertEqual(params["search"], 1)
        self.assertEqual(params["JO"], "주택임대차보호법")
        self.assertEqual(params["datSrcNm"], "대법원")
        self.assertNotIn("query", params)

    def test_empty_result_is_valid(self):
        result, session, _ = self.fetch({1: prec_page(0, 1, [])})
        self.assertEqual(result["ids"], [])
        self.assertEqual(len(session.calls), 1)

    def test_short_page_fails(self):
        with self.assertRaises(collector.CollectionError):
            self.fetch({1: prec_page(3, 1, [11]), 2: prec_page(3, 2, [13])})

    def test_duplicate_ids_fail(self):
        with self.assertRaises(collector.CollectionError) as ctx:
            self.fetch({1: prec_page(3, 1, [11, 12]), 2: prec_page(3, 2, [12])})
        self.assertIn("고유 판례 수 불일치", str(ctx.exception))

    def test_total_change_fails(self):
        with self.assertRaises(collector.CollectionError):
            self.fetch({1: prec_page(3, 1, [11, 12]), 2: prec_page(4, 2, [13, 14])})

    def test_page_number_mismatch_fails(self):
        with self.assertRaises(collector.CollectionError):
            self.fetch({1: prec_page(3, 1, [11, 12]), 2: prec_page(3, 1, [13])})

    def test_missing_id_fails(self):
        page = prec_page(1, 1, [11])
        del page["PrecSearch"]["prec"]["판례일련번호"]
        with self.assertRaises(collector.CollectionError):
            self.fetch({1: page})


# =========================
# 4. 부분 실패 manifest 및 실패분 재수집
# =========================

class PartialFailureTest(CollectorTestCase):
    def test_partial_then_retry_only_failed(self):
        ids = ["101", "102", "103"]

        session = FakeSession(prec_handler(ids, {"102": {"error": "bad"}}))
        status = collector.run_prec(session, FAKE_OC, self.out)

        self.assertEqual(status, "partial")
        first = self.latest_manifest("precedents")
        self.assertEqual(first["expected_count"], 3)
        self.assertEqual(first["collected_count"], 2)
        self.assertEqual(first["failed_ids"], ["102"])
        self.assertEqual(first["target_ids"], ids)
        self.assertIsNone(self.pointer("precedents"))

        first_dir = self.run_dir("precedents", first)
        self.assertTrue((first_dir / "details" / "101.json").exists())
        self.assertFalse((first_dir / "details" / "102.json").exists())
        file_paths = {f["path"] for f in first["files"]}
        self.assertIn(f"runs/{first['run_id']}/details/101.json", file_paths)
        self.assertTrue(all(len(f["sha256"]) == 64 for f in first["files"]))
        first_snapshot = self.snapshot("precedents", first)

        # 재실행: partial 실행의 정상 파일(SHA256 일치)은 재사용, 실패분만 요청
        session = FakeSession(prec_handler(ids))
        status = collector.run_prec(session, FAKE_OC, self.out)

        self.assertEqual(status, "success")
        self.assertEqual(detail_calls(session), ["102"])
        second = self.latest_manifest("precedents")
        self.assertEqual(second["reused_count"], 2)
        self.assertEqual(second["reused_from_runs"], {first["run_id"]: 2})
        self.assertEqual(second["fetched_count"], 1)
        self.assertEqual(self.pointer("precedents")["run_id"], second["run_id"])
        self.assertEqual(
            sorted(p.name for p in (self.run_dir("precedents", second) / "details").iterdir()),
            ["101.json", "102.json", "103.json"],
        )
        # 이전 실행 파일은 그대로
        self.assertEqual(self.snapshot("precedents", first), first_snapshot)

    def test_list_failure_records_failed_run(self):
        session = FakeSession(lambda url, params: prec_page(5, params["page"], ["1"]))
        status = collector.run_prec(session, FAKE_OC, self.out)

        self.assertEqual(status, "failed")
        manifest = self.latest_manifest("precedents")
        self.assertIsNotNone(manifest["error"])
        self.assertEqual(detail_calls(session), [])
        self.assertIsNone(self.pointer("precedents"))

    def test_consecutive_failures_stop_early(self):
        ids = [str(i) for i in range(1, 9)]
        session = FakeSession(prec_handler(ids, {i: {"bad": 1} for i in ids[2:]}))

        status = collector.run_prec(session, FAKE_OC, self.out)

        self.assertEqual(status, "partial")
        manifest = self.latest_manifest("precedents")
        self.assertTrue(manifest["stopped_early"])
        self.assertEqual(manifest["failed_count"], 6)
        self.assertEqual(len(set(detail_calls(session))), 2 + collector.MAX_CONSECUTIVE_FAILURES)

    def test_main_exit_code_partial(self):
        handler = prec_handler(["1", "2"], {"2": {"bad": 1}})
        with mock.patch.object(collector, "load_dotenv"), \
                mock.patch.object(collector.requests, "Session", return_value=FakeSession(handler)):
            code = collector.main(["prec", "--output-dir", str(self.out)])

        self.assertEqual(code, 2)


# =========================
# 5. 데이터셋 무결성 (실행별 독립 데이터셋 + latest_success 포인터)
# =========================

class DatasetIntegrityTest(CollectorTestCase):
    def test_refresh_all_partial_keeps_previous_success_dataset(self):
        ids = ["1", "2", "3", "4"]
        base = self.out / "precedents"

        # 1) 최초 실행 success
        self.assertEqual(collector.run_prec(FakeSession(prec_handler(ids)), FAKE_OC, self.out), "success")
        first = self.latest_manifest("precedents")
        self.assertEqual(self.pointer("precedents")["run_id"], first["run_id"])
        first_snapshot = self.snapshot("precedents", first)

        # 2)~4) 전체 재수집: 1·2는 내용 변경(정상), 3·4는 실패 → partial
        changed = {
            "1": lambda i: prec_detail(i, 판례내용="변경된 본문"),
            "2": lambda i: prec_detail(i, 판례내용="변경된 본문"),
            "3": {"bad": 1},
            "4": {"bad": 1},
        }
        session = FakeSession(prec_handler(ids, changed))
        status = collector.run_prec(session, FAKE_OC, self.out, refresh_all=True)

        self.assertEqual(status, "partial")
        second = self.latest_manifest("precedents")
        self.assertEqual(sorted(set(detail_calls(session))), ids)  # refresh_all은 재사용 없음

        # 5) latest_success 유지
        self.assertEqual(self.pointer("precedents")["run_id"], first["run_id"])
        self.assertEqual(collector.load_latest_success(base)["run_id"], first["run_id"])

        # 6) 기존 성공 데이터셋의 파일 내용과 SHA256 유지
        self.assertEqual(verify_files(base, first["files"]), [])
        self.assertEqual(self.snapshot("precedents", first), first_snapshot)
        old = json.loads((self.run_dir("precedents", first) / "details" / "1.json").read_text(encoding="utf-8"))
        new = json.loads((self.run_dir("precedents", second) / "details" / "1.json").read_text(encoding="utf-8"))
        self.assertEqual(old["PrecService"]["판례내용"], "본문")
        self.assertEqual(new["PrecService"]["판례내용"], "변경된 본문")

        # 7) 증분 실행: 검증된 정상 파일만 재사용하고 본문 API는 호출하지 않음
        session = FakeSession(prec_handler(ids))
        self.assertEqual(collector.run_prec(session, FAKE_OC, self.out), "success")
        third = self.latest_manifest("precedents")
        self.assertEqual(detail_calls(session), [])
        self.assertEqual(third["reused_count"], 4)
        self.assertEqual(third["reused_from_runs"], {first["run_id"]: 4})  # 최근 success 우선

        # 8) 전체 success인 경우에만 포인터 교체
        self.assertEqual(self.pointer("precedents")["run_id"], third["run_id"])
        self.assertEqual(verify_files(base, third["files"]), [])
        self.assertEqual(self.snapshot("precedents", first), first_snapshot)

    def test_changed_or_missing_previous_files_are_refetched(self):
        ids = ["1", "2", "3"]
        collector.run_prec(FakeSession(prec_handler(ids)), FAKE_OC, self.out)
        first = self.latest_manifest("precedents")
        details = self.run_dir("precedents", first) / "details"

        # 이전 실행 파일이 사후에 바뀌거나 사라진 경우 (SHA256 불일치)
        (details / "1.json").write_text(json.dumps(prec_detail("1", 판례내용="조작")), encoding="utf-8")
        (details / "2.json").unlink()

        session = FakeSession(prec_handler(ids))
        self.assertEqual(collector.run_prec(session, FAKE_OC, self.out), "success")
        self.assertEqual(detail_calls(session), ["1", "2"])

    def test_previous_files_with_valid_sha_but_invalid_content_are_refetched(self):
        base = self.out / "precedents"
        old_dir = base / "runs" / "20000101T000000_0000"
        contents = {
            "301": "{broken",
            "302": json.dumps(prec_detail("999")),
            "303": json.dumps(prec_detail("303", 사건번호="")),
            "304": json.dumps(prec_detail("304")),
        }
        files = []
        for prec_id, text in contents.items():
            path = old_dir / "details" / f"{prec_id}.json"
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(text, encoding="utf-8")
            files.append({"path": path.relative_to(base).as_posix(), "sha256": sha256_file(path)})
        (old_dir / "manifest.json").write_text(
            json.dumps({"run_id": old_dir.name, "status": "partial", "files": files}), encoding="utf-8"
        )

        session = FakeSession(prec_handler(list(contents)))
        self.assertEqual(collector.run_prec(session, FAKE_OC, self.out), "success")
        self.assertEqual(detail_calls(session), ["301", "302", "303"])
        self.assertEqual((old_dir / "details" / "301.json").read_text(encoding="utf-8"), "{broken")

    def test_tampered_pointer_is_not_trusted(self):
        collector.run_prec(FakeSession(prec_handler(["1"])), FAKE_OC, self.out)
        first = self.latest_manifest("precedents")
        manifest_path = self.run_dir("precedents", first) / "manifest.json"
        manifest_path.write_text(manifest_path.read_text(encoding="utf-8") + " ", encoding="utf-8")

        self.assertIsNone(collector.load_latest_success(self.out / "precedents"))

    def test_lifelaw_area_failure_keeps_previous_success(self):
        base = self.out / "life_law"
        self.assertEqual(collector.run_lifelaw(FakeSession(lifelaw_handler()), FAKE_KEY, self.out), "success")
        first = self.latest_manifest("life_law")
        first_snapshot = self.snapshot("life_law", first)

        status = collector.run_lifelaw(FakeSession(lifelaw_handler(error_seq="566")), FAKE_KEY, self.out)

        self.assertEqual(status, "partial")
        second = self.latest_manifest("life_law")
        self.assertEqual(self.pointer("life_law")["run_id"], first["run_id"])
        self.assertEqual(verify_files(base, first["files"]), [])
        self.assertEqual(self.snapshot("life_law", first), first_snapshot)
        self.assertTrue((self.run_dir("life_law", second) / "1171" / "rule_class.json").exists())
        self.assertFalse((self.run_dir("life_law", second) / "566").exists())

    def test_qa_failure_keeps_previous_success(self):
        ok = lambda u, p: go_kr([{"onhunqueSeq": 1}])  # noqa: E731
        self.assertEqual(collector.run_qa(FakeSession(ok), FAKE_KEY, self.out), "success")
        first = self.latest_manifest("qa")

        status = collector.run_qa(FakeSession(lambda u, p: go_kr_error()), FAKE_KEY, self.out)

        self.assertEqual(status, "failed")
        self.assertEqual(self.pointer("qa")["run_id"], first["run_id"])
        self.assertEqual(verify_files(self.out / "qa", first["files"]), [])


# =========================
# 6. 요청 상한 (--max-requests)
# =========================

class RequestLimitTest(CollectorTestCase):
    def test_retries_count_toward_limit(self):
        session = collector.LimitedSession(FakeSession(lambda u, p: go_kr_error()), max_requests=2)

        with self.assertRaises(collector.RequestLimitError):
            collector.request_json(session, "https://x", {}, collector.check_data_go_kr, [], 0)

        self.assertEqual(session.count, 2)
        self.assertEqual(len(session.session.calls), 2)

    def test_limit_reached_is_not_success(self):
        ids = ["1", "2", "3", "4"]
        session = collector.LimitedSession(FakeSession(prec_handler(ids)), max_requests=3)

        status = collector.run_prec(session, FAKE_OC, self.out)

        self.assertEqual(status, "partial")
        manifest = self.latest_manifest("precedents")
        self.assertEqual(manifest["request_count"], 3)
        self.assertEqual(manifest["max_requests"], 3)
        self.assertEqual(manifest["failed_ids"], ["3", "4"])
        self.assertTrue(manifest["stopped_early"])
        self.assertIsNone(self.pointer("precedents"))

    def test_main_max_requests_option(self):
        handler = prec_handler(["1", "2"])
        with mock.patch.object(collector, "load_dotenv"), \
                mock.patch.object(collector.requests, "Session", return_value=FakeSession(handler)):
            code = collector.main(["prec", "--output-dir", str(self.out), "--max-requests", "2"])

        self.assertEqual(code, 2)
        self.assertIsNone(self.pointer("precedents"))


# =========================
# 7. 저장 파일 인증값 잔존 검사
# =========================

class StoredSecretTest(CollectorTestCase):
    def test_no_secret_in_any_saved_file(self):
        detail = {"401": lambda i: prec_detail(i, 참조판례=f"https://www.law.go.kr/x?OC={FAKE_OC}")}
        collector.run_prec(FakeSession(prec_handler(["401", "402"], detail)), FAKE_OC, self.out)
        collector.run_lifelaw(FakeSession(lifelaw_handler()), FAKE_KEY, self.out)

        files = [p for p in self.out.rglob("*") if p.is_file()]
        self.assertGreater(len(files), 5)

        for path in files:
            text = path.read_text(encoding="utf-8")
            for secret in (FAKE_OC, FAKE_KEY, quote(FAKE_KEY, safe="")):
                self.assertNotIn(secret, text, path.name)

        page = (self.out / "precedents" / "runs").glob("*/lists/page_001.json")
        self.assertIn("OC=REMOVED", next(page).read_text(encoding="utf-8"))


# =========================
# 생활법령 / 백문백답
# =========================

class LifeLawTest(CollectorTestCase):
    def test_partial_when_area_fails(self):
        session = FakeSession(lifelaw_handler(bad_prec_seq="1406", error_seq="566"))
        status = collector.run_lifelaw(session, FAKE_KEY, self.out)

        self.assertEqual(status, "partial")
        manifest = self.latest_manifest("life_law")
        run_dir = self.run_dir("life_law", manifest)
        self.assertEqual(manifest["target_ids"], ["1171", "1406", "1972", "566", "666"])
        self.assertEqual(sorted(manifest["failed_ids"]), ["1406", "566"])
        self.assertTrue((run_dir / "1171" / "summary_p1.json").exists())
        self.assertFalse((run_dir / "1406").exists())
        self.assertIsNone(self.pointer("life_law"))
        self.assertNotIn(FAKE_KEY, json.dumps(manifest, ensure_ascii=False))

        params = [p for url, p in session.calls if "RuleSummaryItem" in url][0]
        self.assertEqual(params["getGbn"], 1)
        self.assertEqual(params["numOfRows"], 100)

    def test_qa_uses_legacy_classification_and_detects_overflow(self):
        def handler(url, params):
            self.assertEqual(str(params["onhunqnaAstSeq"]), "84")
            self.assertEqual(str(params["onhunqueAstSeq"]), "459")
            self.assertNotIn("pageNo", params)
            return go_kr([{"onhunqueSeq": n} for n in range(100)], total=150)

        status = collector.run_qa(FakeSession(handler), FAKE_KEY, self.out)

        self.assertEqual(status, "failed")
        self.assertFalse(list((self.out / "qa" / "runs").glob("*/84")))

        ok = collector.run_qa(FakeSession(lambda u, p: go_kr([{"onhunqueSeq": 1}, {"onhunqueSeq": 2}])), FAKE_KEY, self.out)
        self.assertEqual(ok, "success")
        manifest = self.latest_manifest("qa")
        self.assertTrue((self.run_dir("qa", manifest) / "84" / "sub_459.json").exists())


class DataGoKrPaginationTest(CollectorTestCase):
    """공공데이터포털 페이지 요청 검증 (생활법령 개요)."""

    def fetch(self, handler, rows=2):
        session = FakeSession(handler)
        return collector.fetch_data_go_kr_pages(
            session, "https://x/RuleSummaryItem", {"csmSeq": "1"}, rows, [FAKE_KEY], 0, paged=True
        ), session

    def test_server_repeating_page_one_with_page_number_one_fails(self):
        items = [{"cnpClsNo": 1}, {"cnpClsNo": 2}]

        with self.assertRaises(collector.CollectionError) as ctx:
            self.fetch(lambda u, p: go_kr(items, total=4, rows=2, page=1))

        self.assertIn("페이지 번호 불일치", str(ctx.exception))

    def test_server_repeating_same_items_with_correct_page_number_fails(self):
        items = [{"cnpClsNo": 1}, {"cnpClsNo": 2}]

        with self.assertRaises(collector.CollectionError) as ctx:
            self.fetch(lambda u, p: go_kr(items, total=4, rows=2, page=p["pageNo"]))

        self.assertIn("같은 항목 반복", str(ctx.exception))

    def test_distinct_pages_succeed_and_string_page_number_accepted(self):
        pages = {
            1: go_kr([{"cnpClsNo": 1}, {"cnpClsNo": 2}], total=3, rows=2, page=1),
            2: go_kr([{"cnpClsNo": 3}], total=3, rows=2, page="2"),
        }
        (result, total), session = self.fetch(lambda u, p: pages[p["pageNo"]])

        self.assertEqual(total, 3)
        self.assertEqual(len(result), 2)
        self.assertEqual([p["pageNo"] for _, p in session.calls], [1, 2])

    def test_negative_total_count_rejected(self):
        with self.assertRaises(collector.ApiError):
            self.fetch(lambda u, p: go_kr([], total=-1, page=1))

    def test_legacy_response_shape_is_compatible(self):
        # 2026-12-14 실제 응답과 같은 구조: pageNo=1(int), numOfRows=100, 항목 키 동일
        item_keys = ["ccfNo", "cciNo", "cnpClsNmLink", "cnpClsNo", "csmSeq", "ov", "title", "tree"]
        items = [{k: f"{k}-{n}" for k in item_keys} for n in range(20)]
        (result, total), _ = self.fetch(lambda u, p: go_kr(items, total=20, rows=100, page=1), rows=100)

        self.assertEqual(total, 20)
        self.assertEqual(len(result), 1)

    def test_identical_records_within_one_page_are_not_rejected(self):
        # 필드 의미가 확인되지 않아 페이지 내부 고유성은 강제하지 않음
        items = [{"title": "같음"}, {"title": "같음"}]
        (result, total), _ = self.fetch(lambda u, p: go_kr(items, total=2, rows=2, page=1))
        self.assertEqual(total, 2)


def check_handler(prec_ids, detail_overrides=None, source_name="대법원"):
    prec = prec_handler(prec_ids, detail_overrides)
    life = lifelaw_handler()

    def handler(url, params):
        if "law.go.kr" in url:
            payload = prec(url, params)
            if url.endswith("lawSearch.do"):
                for item in as_items(payload["PrecSearch"].get("prec")):
                    item["데이터출처명"] = source_name
            return payload
        if "MaskMAnswer" in url:
            return go_kr([{"onhunqueSeq": 1}])
        return life(url, params)

    return handler


def as_items(value):
    return value if isinstance(value, list) else [value] if value else []


ALL_KEYS = {
    collector.PREC_SOURCE: FAKE_OC,
    collector.LIFELAW_SOURCE: FAKE_KEY,
    collector.QA_SOURCE: FAKE_KEY,
}


class RunCheckTest(CollectorTestCase):
    def printed(self):
        return "\n".join(" ".join(map(str, c.args)) for c in self.print.call_args_list)

    def test_all_checks_pass(self):
        status = collector.run_check(FakeSession(check_handler(["1"])), ALL_KEYS)

        self.assertEqual(status, "success")
        self.assertIn("PASS=6 FAIL=0 SKIP=0", self.printed())
        self.assertEqual(list(self.out.iterdir()), [])  # 저장 안 함

    def test_detail_id_mismatch_is_fail(self):
        handler = check_handler(["1"], {"1": lambda i: prec_detail("999")})
        status = collector.run_check(FakeSession(handler), ALL_KEYS)

        self.assertNotEqual(status, "success")
        self.assertIn("CHECK: FAIL | prec_detail", self.printed())
        self.assertIn("판례정보일련번호 불일치", self.printed())
        self.assertNotIn("CHECK: PASS | prec_detail", self.printed())

    def test_masking_failure_is_fail(self):
        with mock.patch.object(collector, "redact", side_effect=lambda value, secrets=(): value):
            status = collector.run_check(FakeSession(check_handler(["1"])), {collector.PREC_SOURCE: FAKE_OC})

        self.assertEqual(status, "failed")
        self.assertIn("CHECK: FAIL | prec_list", self.printed())
        self.assertIn("마스킹 검증 실패", self.printed())

    def test_api_values_are_masked_before_printing(self):
        handler = check_handler(["1"], source_name=f"대법원 /x?OC={FAKE_OC}&k={FAKE_KEY}")
        collector.run_check(FakeSession(handler), ALL_KEYS)

        output = self.printed()
        self.assertIn("CHECK: PASS | prec_list", output)
        for secret in (FAKE_OC, FAKE_KEY, quote(FAKE_KEY, safe="")):
            self.assertNotIn(secret, output)

    def test_skipped_checks_are_not_success(self):
        session = FakeSession(check_handler(["1"]))
        status = collector.run_check(session, {collector.PREC_SOURCE: FAKE_OC, collector.LIFELAW_SOURCE: "", collector.QA_SOURCE: ""})

        self.assertEqual(status, "partial")
        output = self.printed()
        self.assertIn("PASS=2 FAIL=0 SKIP=4", output)
        self.assertIn("CHECK: SKIP | lifelaw_rule_class", output)
        self.assertTrue(all("law.go.kr" in url for url, _ in session.calls))


class RequestCountTest(CollectorTestCase):
    def test_request_count_is_per_source_and_cumulative_is_recorded(self):
        def handler(url, params):
            if "law.go.kr" in url:
                return prec_handler(["1", "2"])(url, params)
            return go_kr([{"onhunqueSeq": 1}])

        session = collector.LimitedSession(FakeSession(handler), max_requests=100)
        collector.run_prec(session, FAKE_OC, self.out)
        collector.run_qa(session, FAKE_KEY, self.out)

        prec = self.latest_manifest("precedents")
        qa = self.latest_manifest("qa")
        self.assertEqual(prec["request_count"], 3)
        self.assertEqual(prec["request_count_cumulative"], 3)
        self.assertEqual(qa["request_count"], 1)
        self.assertEqual(qa["request_count_cumulative"], 4)
        self.assertEqual(qa["max_requests"], 100)


if __name__ == "__main__":
    unittest.main()
