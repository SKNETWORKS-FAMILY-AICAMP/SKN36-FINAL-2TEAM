"""Stage monthly Seoul rental benchmarks and the #84 handoff samples."""

import argparse
import platform
import subprocess
import sys

import pyarrow as pa
import pyarrow.parquet as pq

from data.common.manifest import file_entry, new_run_id, now_kst, read_json, write_json_atomic
from data.common.metadata import generate_metadata
from data.common.pipeline import report_path
from data.common.promotion import DATA, digest, lock, require, staging, token, verify
from data.common.validation import check_files, validate_rows
from data.handling.price import aggregate_seoul_rent_benchmarks as stats
from data.handling.price.run_rent_parcel_link import DATASET as RENT_DATASET, LEDGER, reviewed_run
from data.handling.region.run_sgis_admin_mapping import ADMIN_MASTER, DATASET as REGION_DATASET


DATASET = "regional_rent"
BENCHMARKS = "regional_rent_benchmarks.parquet"
SAMPLES = "rent_price_samples.parquet"
FIELDS = (
    "record_id", "handled_record_id", "contract_date", "contract_month", "sido_code", "sigungu_code",
    "legal_dong_code", "admin_dong_id", "parcel_key", "building_mgmt_no", "price_region_scope",
    "admin_match_status", "housing_type", "rent_type", "contract_type", "deposit_won", "monthly_rent_won",
    "cancellation_status", "quality_status",
)
SAMPLE_SCHEMA = pa.schema([
    *[(key, pa.string()) for key in (
        "handled_record_id", "record_id", "source_transaction_id", "period", "sido_code", "sigungu_code",
        "legal_dong_code", "admin_dong_id", "parcel_key", "building_mgmt_no", "price_region_scope",
        "admin_match_status", "housing_type", "rent_type", "contract_type", "cancellation_status", "sample_status",
        "exclusion_reason", "data_version",
    )],
    ("contract_date", pa.date32()), ("deposit_won", pa.int64()), ("monthly_rent_won", pa.int64()),
])
BENCHMARK_SCHEMA = pa.schema([
    *[(key, pa.string()) for key in (
        "handled_record_id", "region_level", "region_code", "period", "housing_type", "rent_type", "contract_scope",
        "data_version", "sample_status",
    )],
    *[(key, pa.int64()) for key in (
        "source_count", "n", "excluded_count", "renewal_excluded_count", "unknown_excluded_count",
        "cancellation_unconfirmed_count", "admin_unmatched_count", "building_unmatched_count",
    )],
    ("coverage", pa.decimal128(9, 6)),
    *[(f"{stat}_{kind}_won", pa.decimal128(24, 2))
      for kind in ("deposit", "rent") for stat in ("mean", "p25", "median", "p75")],
])


def region_index(table):
    districts = {}
    for row in sorted(table.to_pylist(), key=lambda r: r["handled_record_id"]):
        code = row["sigungu_code"]
        require(row["sido_code"] == "11" and isinstance(code, str) and len(code) == 5
                and code.startswith("11") and code.isascii() and code.isdigit()
                and row["handled_record_id"], "Invalid #79 Seoul geography")
        districts.setdefault(code, row["handled_record_id"])
    require(len(districts) == 25, "Expected all 25 Seoul districts in the validated master")
    return districts


def validate_aggregation(samples, benchmarks, members, expected):
    results = {
        SAMPLES: validate_rows(samples, primary_key=("record_id",), expected_count=expected,
                               not_null=("source_transaction_id", "handled_record_id", "sample_status")),
        BENCHMARKS: validate_rows(
            benchmarks, primary_key=("region_level", "region_code", "period", "housing_type", "rent_type",
                                     "contract_scope", "data_version"),
            not_null=("handled_record_id", "n"),
        ),
    }
    require(all(result["status"] == "PASS" for result in results.values()), f"Invalid output: {results}")
    require(all(row["monthly_rent_won"] is None for row in samples if row["rent_type"] == "JEONSE"),
            "Jeonse entered the monthly rent amounts")
    totals, city_totals = {}, {}
    for row in benchmarks:
        key = tuple(row[k] for k in ("period", "housing_type", "rent_type"))
        n = row["n"]
        require(len(members[row["handled_record_id"]]) == row["source_count"] == n + row["excluded_count"]
                and row["cancellation_unconfirmed_count"] <= n and row["admin_unmatched_count"] <= n
                and row["building_unmatched_count"] <= n, "Invalid counts or coverage")
        require((row["median_deposit_won"] is None) == (n == 0)
                and (row["median_rent_won"] is None) == (n == 0 or row["rent_type"] == "JEONSE"),
                "Invalid empty or Jeonse aggregate")
        if row["region_level"] == "SIGUNGU":
            totals[key] = totals.get(key, 0) + n
        else:
            city_totals[key] = n
    require(totals == city_totals and sum(city_totals.values()) ==
            sum(row["sample_status"] == "INCLUDED" for row in samples),
            "City, district and eligible transaction counts do not reconcile")
    return results


def run(args, run_id, root=DATA):
    root = root.resolve()
    stage = root / staging(DATASET, run_id)
    management = root / "validation" / DATASET / "handling/runs" / run_id
    pipeline_file = report_path(root, DATASET, run_id)
    pipeline = dict(dataset_id=DATASET, run_id=run_id, status="RUNNING", started_at=now_kst(), stages=[])
    with lock(pipeline_file.parents[2]):
        require(not any(p.exists() for p in (stage, management, pipeline_file)), f"Run already exists: {run_id}")
        write_json_atomic(pipeline_file, pipeline)
        try:
            rent_files, rent_evidence, _, _ = reviewed_run(root, RENT_DATASET, args.rent_run, (LEDGER,))
            geo_files, geo_evidence, _, _ = reviewed_run(root, REGION_DATASET, args.region_run, (ADMIN_MASTER,))
            rent_path, geo_path = rent_files[LEDGER], geo_files[ADMIN_MASTER]
            entries = [file_entry(p, root) for p in sorted(set(rent_evidence + geo_evidence))]
            version = digest([stats.VERSION, args.min_sample, file_entry(rent_path, root)["sha256"],
                              file_entry(geo_path, root)["sha256"]])
            test_file = root / "tests/test_seoul_rent_benchmarks.py"
            context = dict(
                python=platform.python_version(), pyarrow=pa.__version__, data_version=version,
                implementation=[file_entry(p, root) for p in (DATA / "handling/price/run_seoul_rent_benchmarks.py",
                                                              DATA / "handling/price/aggregate_seoul_rent_benchmarks.py",
                                                              test_file)],
            )
            if args.previous_run:
                require(token(args.previous_run) != run_id, "Use a separate comparison run")
                previous = management.parent / args.previous_run
                prior = read_json(previous / "manifest.json")
                require(prior["inputs"] == entries and read_json(previous / "run_context.json") == context,
                        "Reproducibility requires the same inputs, implementation and environment")
                verify(root, prior["outputs"])

            test_status = "NOT_RUN"
            if args.run_tests:
                tested = subprocess.run([sys.executable, "-m", "pytest", "-q", str(test_file)], cwd=root.parent, check=False)
                test_status = "PASS" if tested.returncode == 0 else "FAIL"

            districts = region_index(pq.ParquetFile(geo_path).read(
                columns=["sido_code", "sigungu_code", "handled_record_id"]))
            rent = pq.ParquetFile(rent_path)
            transactions = (row for batch in rent.iter_batches(columns=list(FIELDS)) for row in batch.to_pylist())
            samples, benchmarks, members, audit = stats.aggregate(transactions, districts, version, args.min_sample)
            results = validate_aggregation(samples, benchmarks, members, rent.metadata.num_rows)
            stage.mkdir(parents=True)
            for name, rows, schema in ((SAMPLES, samples, SAMPLE_SCHEMA), (BENCHMARKS, benchmarks, BENCHMARK_SCHEMA)):
                table = pa.Table.from_pylist(rows, schema=schema)
                pq.write_table(table, stage / name, compression="zstd")
                require(pq.ParquetFile(stage / name).read().equals(table), f"Parquet round trip failed: {name}")
            require(check_files(root, entries), "Input evidence changed during handling")

            def rel(path):
                return path.relative_to(root).as_posix()

            def edge(name, rid, source, sid, role):
                return dict(output_file=rel(stage / name), handled_record_id=rid, input_file=rel(source),
                            input_record_id=sid, relation_type=role, lineage_id=digest([name, rid]))

            def lineage():
                for row in samples:
                    yield edge(SAMPLES, row["handled_record_id"], rent_path, row["source_transaction_id"], "TRANSACTION")
                for row in benchmarks:
                    rid = row["handled_record_id"]
                    area = row["region_code"] if row["region_level"] == "SIGUNGU" else min(districts)
                    yield edge(BENCHMARKS, rid, geo_path, districts[area], "REGION_SCOPE")
                    for sid in members[rid]:
                        yield edge(BENCHMARKS, rid, stage / SAMPLES, sid, "SAMPLE_DISPOSITION")

            pipeline["stages"].append(dict(stage="handle", status="PASS"))
            warnings = []
            if any(r["cancellation_unconfirmed_count"] for r in benchmarks):
                warnings.append("취소 여부 미제공 거래를 포함하고 미확인 건수를 별도 기록했습니다.")
            report = generate_metadata(
                DATASET, run_id, [e["path"] for e in entries], [SAMPLES, BENCHMARKS],
                id_columns={rel(path): "handled_record_id" for path in
                            (rent_path, geo_path, stage / SAMPLES, stage / BENCHMARKS)},
                relations=lineage(), results=results, features={"DH-062": [SAMPLES, BENCHMARKS]}, actor=args.actor,
                previous_run=args.previous_run, pytest_status=test_status, warnings=warnings, root=root,
                definitions=[("coverage", "집계 조건 내 전체 원장 거래 대비 유효 신규 시세 표본 비율", "표본 정산"),
                             ("p25/median/p75", "정렬된 원거래에 선형 분위수 보간, 원 단위 소수 둘째 자리 반올림", "비교 시세")],
            )
            write_json_atomic(management / "rent_benchmark_audit.json", dict(
                transaction_dispositions=audit, input_records=rent.metadata.num_rows, periods=sorted({r["period"] for r in benchmarks}),
                region_mapping_unmatched_counts_scope="INCLUDED", low_sample_threshold=args.min_sample,
                low_sample_rows=sum(0 < r["n"] < args.min_sample for r in benchmarks),
            ))
            write_json_atomic(management / "run_context.json", context)
            pipeline["stages"].append(dict(stage="validate_metadata", status=report["status"]))
            pipeline["status"] = ("FAILED" if report["status"] == "FAIL" else "PENDING_APPROVAL"
                                  if report["pytest_status"] == report["reproducibility"] == "PASS" else "PENDING_VALIDATION")
        except Exception as exc:
            pipeline.update(status="FAILED", error_type=type(exc).__name__)
            raise
        finally:
            pipeline["finished_at"] = now_kst()
            write_json_atomic(pipeline_file, pipeline)
    return pipeline


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--rent-run", required=True, help="Validated #83 run ID")
    parser.add_argument("--region-run", required=True, help="Validated #79 region_master run ID")
    parser.add_argument("--actor", required=True)
    parser.add_argument("--run-id")
    parser.add_argument("--previous-run")
    parser.add_argument("--min-sample", type=int, default=30)
    parser.add_argument("--run-tests", action="store_true")
    args = parser.parse_args()
    if not args.actor.strip() or args.min_sample <= 0:
        parser.error("Use a nonempty actor and a positive minimum sample")
    run_id = token(args.run_id or new_run_id())
    report = run(args, run_id)
    print(f"{DATASET} {run_id}: {report['status']}")
    return int(report["status"] == "FAILED")


if __name__ == "__main__":
    raise SystemExit(main())
