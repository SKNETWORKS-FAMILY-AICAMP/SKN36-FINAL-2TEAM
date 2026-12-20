"""생활비 기준값 핸들링 합성 테스트 (Issue #89). 실제 MDIS 자료를 사용하지 않는다."""
import argparse
import json
from fractions import Fraction
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest

from data.common.manifest import read_json, sha256_file, write_json_atomic
from data.common.promotion import staging
from data.handling.living import handle_living_expenses as living
from data.handling.living import run_living_expenses_handling as runner

RUN_IN = "20260101T000000_aaaa"


def cfg():
    return runner.load_config()


def row(i, *, size=1, head="1", region="11", total=100, rent=30, transport=10, hw=1.0, pw=1.0, exceed=False):
    def krw(v):
        return None if v is None else v * 10000
    return {
        "record_id": f"r{i:04d}", "household_size": size, "household_head_code": head,
        "survey_region_code": region, "total_living_expense_krw": krw(total),
        "monthly_rent_expense_krw": krw(rent), "transportation_expense_krw": krw(transport),
        "total_living_expense_manwon": total, "food_expense_manwon": 10, "monthly_rent_expense_manwon": rent,
        "housing_management_expense_manwon": 1, "education_expense_manwon": 1, "communication_expense_manwon": 1,
        "transportation_expense_manwon": transport, "culture_recreation_expense_manwon": 1,
        "household_weight": hw, "person_weight": pw, "items_exceed_total": exceed, "duplicate_row_group_size": None,
    }


SOURCE = {"dataset_id": "youth_life_survey_2024", "run_id": RUN_IN, "survey_year": 2024, "reference_year": 2023,
          "expense_period": "monthly_average"}


def by(benchmarks, pop, measure, weight="household_weight"):
    return next(b for b in benchmarks if (b["population_id"], b["measure_id"], b["weight_type"]) == (pop, measure, weight))


# ---------------------------------------------------------------- 계산 규칙

def test_weighted_quantile_inverse_cdf_exact():
    pairs = [(v, 1.0, f"r{v}") for v in (40, 10, 30, 20)]
    assert living.weighted_quantiles(pairs, ["0.25", "0.5", "0.75"]) == [10, 20, 30]
    skew = [(10, 1.0, "a"), (20, 3.0, "b")]
    assert living.weighted_quantile(skew, "0.25") == 10
    assert living.weighted_quantile(skew, "0.5") == 20
    # 같은 값은 record_id 순서로 정렬되어 결과가 결정적이다
    assert living.weighted_quantile([(5, 1.0, "b"), (5, 1.0, "a")], "0.5") == 5


def test_weighted_mean_exact_and_round_half_up():
    pairs = [(1, 1.0, "a"), (2, 1.0, "b")]
    assert living.weighted_mean(pairs) == Fraction(3, 2)
    assert living.round_half_up(Fraction(3, 2)) == 2
    assert living.round_half_up(Fraction(5, 2)) == 3  # 은행가 반올림이 아님
    assert living.weighted_mean([(10, 1.0, "a"), (20, 3.0, "b")]) == Fraction(35, 2)


def test_kish_n_eff():
    assert living.kish_n_eff([1.0] * 10) == pytest.approx(10.0)
    assert living.kish_n_eff([1.0, 3.0]) == pytest.approx(16 / 10)


def test_single_household_filter_and_population():
    rows = [row(1), row(2, size=2), row(3, head="2"), row(4, region="21")]
    c = cfg()
    s2 = next(p for p in c["populations"] if p["id"] == "S2")
    s1 = next(p for p in c["populations"] if p["id"] == "S1")
    assert [r["record_id"] for r in living.population_rows(rows, s2, c["single_household"])] == ["r0001"]
    assert [r["record_id"] for r in living.population_rows(rows, s1, c["single_household"])] == ["r0001", "r0004"]


def test_household_and_person_weight_same_valid_sample():
    rows = [row(i, total=100 + i, hw=1.0 + i, pw=2.0) for i in range(40)]
    b, _, _, _ = living.compute(rows, cfg(), SOURCE)
    hh, pw = by(b, "S2", "B"), by(b, "S2", "B", "person_weight")
    assert hh["n_valid"] == pw["n_valid"] == 40
    assert hh["weighted_mean_krw"] != pw["weighted_mean_krw"]  # 가중치 차이는 결과에 반영된다
    expected = living.round_half_up(living.weighted_mean([((100 + i - 30) * 10000, 1.0 + i, f"r{i:04d}")
                                                          for i in range(40)]))
    assert hh["weighted_mean_krw"] == expected


def test_zero_is_not_missing_and_rent_zero_kept():
    rows = ([row(i, rent=0 if i < 20 else 30) for i in range(40)]
            + [row(98, total=30, rent=30), row(99, total=None, rent=0)])
    b, _, _, s = living.compute(rows, cfg(), SOURCE)
    s2b = by(b, "S2", "B")
    assert s2b["n_population"] == 42 and s2b["n_valid"] == 41
    assert s2b["excluded_missing_value"] == 1      # 결측은 제외 (0으로 바꾸지 않음)
    assert s2b["zero_value_count"] == 1            # 파생값 0은 유효값
    assert by(b, "S2", "A")["zero_value_count"] == 0
    assert by(b, "S2_RENT_POSITIVE", "B")["n_population"] == 21  # 월세 0 가구는 기본 모집단에만 남는다


def test_negative_derived_excluded_input_preserved():
    rows = [row(i) for i in range(40)] + [row(50, total=20, rent=30)]
    before = json.dumps(rows, sort_keys=True)
    b, _, lineage, _ = living.compute(rows, cfg(), SOURCE)
    assert json.dumps(rows, sort_keys=True) == before
    s2b = by(b, "S2", "B")
    assert s2b["excluded_negative_derived"] == 1 and s2b["n_valid"] == 40
    assert s2b["p25_krw"] >= 0  # 0으로 자르지 않고 제외한다
    assert by(b, "S2", "A")["n_valid"] == 41
    assert ("living_expense_benchmarks.parquet", s2b["handled_record_id"], "r0050",
            "EXCLUDED_NEGATIVE_DERIVED") in lineage


def test_krw_not_multiplied_again():
    rows = [row(i, total=100, rent=0) for i in range(40)]
    b, _, _, _ = living.compute(rows, cfg(), SOURCE)
    assert by(b, "S2", "A")["weighted_mean_krw"] == 100 * 10000


def test_small_sample_suppressed():
    rows = [row(i) for i in range(9)] + [row(100 + i, region="21") for i in range(15)]
    b, d, _, _ = living.compute(rows, cfg(), SOURCE)
    s2b = by(b, "S2", "B")
    assert s2b["disclosure_status"] == "SUPPRESSED_SMALL_N"
    assert s2b["weighted_mean_krw"] is None and s2b["weighted_median_krw"] is None
    assert not [x for x in d if x["benchmark_handled_record_id"] == s2b["handled_record_id"]]
    assert by(b, "S1", "B")["disclosure_status"] == "INTERNAL_ONLY_BELOW_THRESHOLD"  # 10 <= n=24 < 30
    many = living.compute([row(i) for i in range(40)], cfg(), SOURCE)[0]
    assert by(many, "S2", "B")["disclosure_status"] == "REFERENCE_CANDIDATE"
    assert by(many, "S2", "A")["disclosure_status"] == "INTERNAL_COMPARISON_ONLY"


def test_items_exceed_total_kept_with_warning():
    rows = [row(i, exceed=(i < 3)) for i in range(40)]
    b, _, _, _ = living.compute(rows, cfg(), SOURCE)
    s2b = by(b, "S2", "B")
    assert s2b["n_valid"] == 40 and s2b["items_exceed_total_count"] == 3
    assert s2b["items_exceed_total_impact_ratio"] is not None


# ---------------------------------------------------------------- 실행기 (합성 제한 root)

def make_root(tmp_path, rows, **manifest_override):
    root = (tmp_path / "restricted").resolve()
    base = root / "youth_life_survey_2024"
    run_dir = base / "runs" / RUN_IN
    run_dir.mkdir(parents=True)
    full = []
    for r in rows:
        full.append({"age_group_code": "2", **r})
    data = run_dir / "youth_life_survey_2024_cleaned.parquet"
    pq.write_table(pa.Table.from_pylist(full), data)
    for name in ("schema.json", "validation_report.json"):
        write_json_atomic(run_dir / name, {"run_id": RUN_IN})
    files = [{"path": f"runs/{RUN_IN}/{n}", "sha256": sha256_file(run_dir / n)}
             for n in ("youth_life_survey_2024_cleaned.parquet", "schema.json", "validation_report.json")]
    manifest = {
        "dataset_id": "youth_life_survey_2024", "source_id": "youth_life_survey", "run_id": RUN_IN, "status": "success",
        "sharing_status": "restricted", "files": files,
        "output_record_counts": {data.name: len(rows)}, "data_file_sha256": {data.name: sha256_file(data)},
        "survey": {"survey_year": 2024, "reference_year": 2023, "expense_period": "monthly_average"},
        "amount_unit": {"multiplier": 10000, "normalized_unit": "KRW"},
    }
    manifest.update(manifest_override)
    write_json_atomic(run_dir / "manifest.json", manifest)
    write_json_atomic(base / "latest_success.json", {
        "run_id": RUN_IN, "manifest": f"runs/{RUN_IN}/manifest.json",
        "manifest_sha256": sha256_file(run_dir / "manifest.json"),
    })
    return root


def args(run_id, previous=None):
    return argparse.Namespace(actor="tester", config=runner.CONFIG_PATH, run_id=run_id,
                              previous_run=previous, run_tests=False)


def test_runner_outputs_stay_in_root_and_reproduce(tmp_path, capsys):
    rows = [row(i, total=100 + i, hw=1.0 + (i % 3)) for i in range(40)] + [row(200 + i, region="21") for i in range(40)]
    root = make_root(tmp_path, rows)
    c = cfg()
    r1 = runner.build_run(args("20260102T000000_bbbb"), root, "20260102T000000_bbbb", c)
    r2 = runner.build_run(args("20260102T000001_cccc", "20260102T000000_bbbb"), root, "20260102T000001_cccc", c)
    assert r1["status"] == "PENDING_VALIDATION" and r2["status"] == "PENDING_VALIDATION"

    report = read_json(root / "validation/living_expenses/handling/runs/20260102T000001_cccc/validation_report.json")
    assert report["reproducibility"] == "PASS" and report["lineage_integrity"] == "PASS"
    assert report["pytest_status"] == "NOT_RUN"  # 미실행 테스트를 PASS로 기록하지 않음
    manifest = read_json(root / "validation/living_expenses/handling/runs/20260102T000001_cccc/manifest.json")
    for entry in manifest["outputs"] + manifest["inputs"]:
        assert (root / entry["path"]).resolve().is_relative_to(root)
    for name in ("schema.json", "data_dictionary.xlsx", "feature_definition.xlsx", "handling_report.md",
                 "run_context.json", "living_expenses_summary.json"):
        assert (root / "validation/living_expenses/handling/runs/20260102T000001_cccc" / name).is_file()
    elig = read_json(root / "validation/living_expenses/handling/service_eligibility.json")
    assert all(a["eligibility_status"] == "PENDING" and not a["service_eligible"] for a in elig["approvals"])

    table = pq.read_table(root / staging("living_expenses", "20260102T000000_bbbb") / runner.BENCHMARKS).to_pylist()
    assert {t["service_status"] for t in table} == {"BLOCKED_PENDING_MDIS_TERMS"}

    out = capsys.readouterr().out
    amounts = {str(t["weighted_mean_krw"]) for t in table if t["weighted_mean_krw"]}
    assert not any(a in out for a in amounts)  # 콘솔에 금액 미노출
    summary = json.dumps(read_json(
        root / "validation/living_expenses/handling/runs/20260102T000000_bbbb/living_expenses_summary.json"))
    assert not any(a in summary for a in amounts)


def test_runner_refuses_root_inside_repo_or_unapproved(tmp_path):
    with pytest.raises(ValueError):
        runner.restricted_root(runner.REPO_DATA / "storage", [runner.REPO_DATA / "storage"])
    with pytest.raises(ValueError):  # 레포 밖이어도 승인 목록에 없으면 거부
        runner.restricted_root(tmp_path, cfg()["approved_restricted_roots"])
    assert cfg()["approved_restricted_roots"] == ["C:/FHI_restricted/mdis"]


# ---------------------------------------------------------------- GPT 교차 검수 재현 (v2)

@pytest.mark.parametrize("w", [float("nan"), float("inf"), float("-inf"), 0.0, -1.0, 0, True, None, "1.0"])
def test_invalid_weights_rejected(w):
    assert not living.valid_weight(w)


def test_valid_weights_accepted():
    assert living.valid_weight(1.5) and living.valid_weight(2)


def test_infinite_weight_row_excluded_without_overflow():
    rows = [row(i) for i in range(40)] + [row(90, hw=float("inf")), row(91, pw=float("-inf")), row(92, hw=float("nan"))]
    b, _, _, _ = living.compute(rows, cfg(), SOURCE)
    s2b = by(b, "S2", "B")
    assert s2b["excluded_invalid_weight"] == 3 and s2b["n_valid"] == 40


def test_impact_ratio_zero_base_mean_is_null_with_status():
    # 모든 값이 0원 (총생활비 = 월세) → 평균 0. 0원은 유효값으로 남는다.
    rows = [row(i, total=30, rent=30, exceed=(i < 2)) for i in range(40)]
    b, _, _, _ = living.compute(rows, cfg(), SOURCE)
    s2b = by(b, "S2", "B")
    assert s2b["n_valid"] == 40 and s2b["zero_value_count"] == 40
    assert s2b["weighted_mean_krw"] == 0
    assert s2b["items_exceed_total_impact_ratio"] is None
    assert s2b["items_exceed_total_impact_status"] == "NOT_COMPUTED_ZERO_BASE_MEAN"
    plain = living.compute([row(i) for i in range(40)], cfg(), SOURCE)[0]
    assert by(plain, "S2", "B")["items_exceed_total_impact_status"] == "NOT_APPLICABLE_NO_FLAGGED_ROWS"


def test_distribution_lineage_relation_is_same_sample():
    _, d, lineage, _ = living.compute([row(i) for i in range(40)], cfg(), SOURCE)
    rels = {kind for out, _, _, kind in lineage if out == "living_expense_distribution.parquet"}
    assert rels == {"USES_SAME_SAMPLE_AS"}
    assert sum(1 for out, *_ in lineage if out == "living_expense_distribution.parquet") == len(d)  # 행당 1개


@pytest.mark.parametrize("override", [
    {"dataset_id": "youth_life_survey_2022"},
    {"source_id": "other"},
    {"survey": {"survey_year": 2023, "reference_year": 2023, "expense_period": "monthly_average"}},
    {"survey": {"survey_year": 2024, "reference_year": 2024, "expense_period": "monthly_average"}},
])
def test_manifest_identity_checked(tmp_path, override):
    root = make_root(tmp_path, [row(i) for i in range(40)], **override)
    with pytest.raises(ValueError):
        runner.prepare_input(root, cfg())


def test_unknown_age_code_rejected(tmp_path):
    rows = [row(i) for i in range(40)] + [{**row(99), "age_group_code": "9"}]
    root = make_root(tmp_path, rows)
    runner.prepare_input(root, cfg())  # 입력 해시·manifest 검증은 통과
    with pytest.raises(ValueError, match="연령 코드"):
        runner.build_run(args("20260104T000000_ffff"), root, "20260104T000000_ffff", cfg())


def test_reproducibility_check_detects_tampered_previous(tmp_path):
    from data.handling.run_checks import compare_with_previous
    root = make_root(tmp_path, [row(i) for i in range(40)])
    c = cfg()
    runner.build_run(args("20260106T000000_aaaa"), root, "20260106T000000_aaaa", c)
    runner.build_run(args("20260106T000001_bbbb", "20260106T000000_aaaa"), root, "20260106T000001_bbbb", c)
    check = read_json(root / "validation/living_expenses/handling/runs/20260106T000001_bbbb/reproducibility_check.json")
    assert check["data_files"] == check["lineage"] == check["manifest_hashes_verified"] == "PASS"
    first = root / staging("living_expenses", "20260106T000000_aaaa") / runner.DISTRIBUTION
    first.write_bytes(first.read_bytes() + b"x")
    again = compare_with_previous(root, "living_expenses", "20260106T000000_aaaa", "20260106T000001_bbbb")
    assert again["manifest_hashes_verified"] == "FAIL" and again["lineage"] == "FAIL"


def test_failed_run_isolated_and_previous_kept(tmp_path):
    rows = [row(i) for i in range(40)]
    root = make_root(tmp_path, rows)
    c = cfg()
    runner.build_run(args("20260103T000000_dddd"), root, "20260103T000000_dddd", c)
    first = root / staging("living_expenses", "20260103T000000_dddd") / runner.BENCHMARKS
    digest_before = sha256_file(first)
    # 입력 변조 → 다음 실행은 실패, 이전 실행은 그대로
    data = root / "youth_life_survey_2024/runs" / RUN_IN / "youth_life_survey_2024_cleaned.parquet"
    data.write_bytes(data.read_bytes() + b"x")
    with pytest.raises(ValueError):
        runner.build_run(args("20260103T000001_eeee"), root, "20260103T000001_eeee", c)
    pipeline = read_json(root / "validation/living_expenses/pipeline/runs/20260103T000001_eeee/pipeline_report.json")
    assert pipeline["status"] == "FAILED"
    assert not (root / "validation/living_expenses/handling/runs/20260103T000001_eeee").exists()
    assert sha256_file(first) == digest_before
    with pytest.raises(ValueError):  # 같은 실행 ID 재사용 금지
        runner.build_run(args("20260103T000000_dddd"), root, "20260103T000000_dddd", c)
