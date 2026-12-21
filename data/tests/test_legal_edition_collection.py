import json
from datetime import date
from unittest.mock import Mock

import pytest

from data.collection import collect_rental_laws as collector
from data.preprocessing import preprocess_rental_laws as preprocessor
from data.handling.legal import handle_laws
from data.handling.legal.handle_law_references import build_references
from data.handling.legal.common import make_id, read_jsonl
from data.common.manifest import file_entry, write_json_atomic


def make_law(effective="20260101"):
    return {
        "법령ID": "000001",
        "법령일련번호": "123456",
        "법령명한글": "테스트법",
        "현행연혁코드": "현행",
        "시행일자": effective,
        "공포일자": "20250101",
        "공포번호": "12345",
    }


def make_body(effective="20260101"):
    return {
        "법령키": "test-law-key",
        "기본정보": {
            "법령ID": "000001",
            "법령명_한글": "테스트법",
            "시행일자": effective,
            "공포일자": "20250101",
            "공포번호": "12345",
        },
        "조문": {
            "조문단위": [{
                "조문키": "test-article",
                "조문번호": "1",
                "조문가지번호": "0",
                "조문여부": "조문",
                "조문내용": "제1조 테스트 조문",
                "조문시행일자": effective,
                "항": {
                    "항번호": "1",
                    "항내용": "제1조 관련 조문",
                },
            }],
        },
    }


def mock_api(monkeypatch, laws, body, total=None):
    api = Mock(side_effect=[
        {
            "LawSearch": {
                "totalCnt": len(laws) if total is None else total,
                "law": laws,
            },
        },
        {"법령": body},
    ])

    monkeypatch.setattr(collector, "request_api", api)

    return api


def test_collection_uses_effective_date(monkeypatch):
    api = mock_api(
        monkeypatch,
        [make_law()],
        make_body(),
    )

    result = collector.collect_law(
        Mock(), "테스트법", "20261221",
    )

    assert result["source_request"] == {
        "target": "eflaw",
        "MST": "123456",
        "efYd": "20260101",
    }

    call = api.call_args_list[1]

    assert call.args[1:] == ("lawService.do", "eflaw")
    assert call.kwargs["MST"] == "123456"
    assert call.kwargs["efYd"] == "20260101"


@pytest.mark.parametrize(
    "field,value",
    [
        ("법령ID", "999999"),
        ("공포번호", "99999"),
        ("공포일자", "20250102"),
        ("시행일자", "20260102"),
    ],
)
def test_metadata_mismatch(monkeypatch, field, value):
    body = make_body()
    body["기본정보"][field] = value

    mock_api(monkeypatch, [make_law()], body)

    with pytest.raises(ValueError):
        collector.collect_law(
            Mock(), "테스트법", "20261221",
        )


def test_future_edition_rejected(monkeypatch):
    api = mock_api(
        monkeypatch,
        [make_law("20270101")],
        make_body("20270101"),
    )

    with pytest.raises(ValueError):
        collector.collect_law(
            Mock(), "테스트법", "20261221",
        )

    assert api.call_count == 1


def test_future_article_rejected(monkeypatch):
    body = make_body()

    body["조문"]["조문단위"][0][
        "조문시행일자"
    ] = "20270101"

    mock_api(monkeypatch, [make_law()], body)

    with pytest.raises(ValueError):
        collector.collect_law(
            Mock(), "테스트법", "20261221",
        )


def test_ambiguous_edition_rejected(monkeypatch):
    mock_api(
        monkeypatch,
        [make_law(), make_law("20260201")],
        make_body(),
    )

    with pytest.raises(ValueError):
        collector.collect_law(
            Mock(), "테스트법", "20261221",
        )


def test_incomplete_search_rejected(monkeypatch):
    mock_api(
        monkeypatch,
        [make_law()],
        make_body(),
        total=2,
    )

    with pytest.raises(ValueError):
        collector.collect_law(
            Mock(), "테스트법", "20261221",
        )


def test_empty_article_rejected(monkeypatch):
    body = make_body()
    body["조문"]["조문단위"] = []

    mock_api(monkeypatch, [make_law()], body)

    with pytest.raises(ValueError):
        collector.collect_law(
            Mock(), "테스트법", "20261221",
        )


def test_composite_edition_identity():
    first = {
        "law_id": "000001",
        "law_mst": "123456",
        "effective_from": "2026-01-01",
    }

    second = {
        **first,
        "effective_from": "2026-02-01",
    }

    first_key = handle_laws.edition_key(first)
    second_key = handle_laws.edition_key(second)

    assert first_key != second_key
    assert make_id(*first_key) != make_id(*second_key)
    assert make_id(*first_key) == make_id(*first_key)


def test_multiple_editions_pipeline(tmp_path, monkeypatch):
    data_dir = tmp_path / "data"

    raw = data_dir / "storage/raw/legal/rental_laws/runs"
    interim = data_dir / "storage/interim/legal"
    staging = data_dir / "storage/processed/.staging/legal_rag"

    source_run = "20261221T000000_abcd"
    folder = raw / source_run
    folder.mkdir(parents=True)

    records = []

    # 동일 법령 ID와 MST, 서로 다른 시행일
    for effective in ("20260101", "20260201"):
        records.append({
            "source": "TEST",
            "source_url": (
                "https://www.law.go.kr/LSW/"
                "lsInfoP.do?lsiSeq=123456"
            ),
            "source_request": {
                "target": "eflaw",
                "MST": "123456",
                "efYd": effective,
            },
            "collected_at": "2026-12-21T00:00:00+09:00",
            "법령": make_body(effective),
        })

    source_path = folder / "rental_laws.json"
    write_json_atomic(source_path, records)

    write_json_atomic(folder / "manifest.json", {
        "dataset_id": "rental_laws",
        "run_id": source_run,
        "status": "success",
        "reference_date": "2026-12-21",
        "expected_count": 2,
        "collected_count": 2,
        "files": [file_entry(source_path, data_dir)],
    })

    monkeypatch.setattr(preprocessor, "DATA", data_dir)
    monkeypatch.setattr(preprocessor, "RAW", raw)

    preprocessing_runs = interim / "rental_laws/runs"

    monkeypatch.setattr(
        preprocessor, "INTERIM", preprocessing_runs,
    )

    preprocessor.main(source_run)

    preprocess_folder, = list(preprocessing_runs.iterdir())

    metadata = read_jsonl(
        preprocess_folder / "rental_law_metadata_cleaned.jsonl"
    )

    assert len(metadata) == 2
    assert len({r["record_id"] for r in metadata}) == 2

    monkeypatch.setattr(handle_laws, "DATA", data_dir)
    monkeypatch.setattr(handle_laws, "INTERIM_DIR", interim)
    monkeypatch.setattr(handle_laws, "STAGING_DIR", staging)

    run_id = "20261221T010000_abcd"

    handle_laws.main(
        date(2026, 12, 21),
        run_id=run_id,
        preprocess_run=preprocess_folder.name,
    )

    output = staging / "runs" / run_id

    laws = read_jsonl(output / "law_records.jsonl")
    nodes = read_jsonl(output / "law_article_nodes.jsonl")

    masters = [
        r for r in laws
        if r["record_type"] == "metadata"
    ]

    assert len({r["law_edition_id"] for r in masters}) == 2

    articles = {
        r["handled_record_id"]: r
        for r in laws
        if r["record_type"] == "article"
    }

    assert len(articles) == 2
    assert len(nodes) == 2

    for node in nodes:
        parent = articles[node["article_id"]]

        assert node["law_edition_id"] == parent["law_edition_id"]
        assert node["effective_from"] == parent["effective_from"]

    # 동일 MST의 다른 시행 판본으로 참조가 연결되지 않아야 함
    indexed = {
        r["handled_record_id"]: r
        for r in laws + nodes
    }

    references = build_references(laws, nodes)

    assert references

    for ref in references:
        source = indexed[ref["source_handled_record_id"]]

        assert len(ref["candidate_record_ids"]) == 1

        target = indexed[ref["candidate_record_ids"][0]]

        assert source["law_edition_id"] == target["law_edition_id"]
        assert ref["reference_verified"] is False