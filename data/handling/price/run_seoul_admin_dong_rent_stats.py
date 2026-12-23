"""Stage rental-price distributions for the current Seoul administrative geography."""

import argparse
import platform
import subprocess
import sys
from collections import Counter

import pyarrow as pa
import pyarrow.parquet as pq

from data.common.manifest import file_entry, new_run_id, now_kst, read_json, write_json_atomic
from data.common.metadata import generate_metadata
from data.common.pipeline import report_path
from data.common.promotion import DATA, digest, lock, require, staging, token, verify
from data.common.validation import validate_rows
from data.handling.housing import run_navigation_building_link as housing
from data.handling.price import run_seoul_rent_benchmarks as regional
from data.handling.price.run_rent_parcel_link import DATASET as RENT_DATASET, LEDGER, reviewed_run
from data.handling.region import run_sgis_admin_mapping as region
from data.integration import assign_rent_current_admin_dongs as current
from data.integration.link_rent_parcels import detached_cohorts


DATASET = "admin_dong_rent"
ASSIGNMENTS = "admin_dong_rent_assignments.parquet"
STATISTICS = "admin_dong_rent_stats.parquet"
CROSSWALK = "legal_admin_mapping.parquet"
LEGAL_MASTER = "legal_region_master.parquet"
TEST_PATH = "tests/test_seoul_admin_dong_rent_stats.py"

ASSIGNMENT_SCHEMA = pa.schema([
    *[(column, pa.string()) for column in (
        "handled_record_id", "record_id", "sample_id", "sigungu_code", "period", "housing_type", "rent_type",
        "legal_dong_code", "parcel_key", "admin_dong_id", "assignment_method", "cancellation_status", "data_version",
    )],
    ("geography_reference_date", pa.date32()), ("build_year", pa.int64()),
    ("deposit_won", pa.int64()), ("monthly_rent_won", pa.int64()),
])
HISTOGRAM = pa.list_(pa.struct([
    ("lower_won", pa.int64()), ("upper_exclusive_won", pa.int64()), ("n", pa.int64()),
]))
STAT_SCHEMA = pa.schema([
    *[(column, pa.string()) for column in (
        "handled_record_id", "admin_dong_id", "sigungu_code", "period", "housing_type", "rent_type",
        "contract_scope", "data_version", "sample_status",
    )],
    ("geography_reference_date", pa.date32()), ("n", pa.int64()), ("cancellation_unconfirmed_count", pa.int64()),
    ("deposit_histogram", HISTOGRAM), ("rent_histogram", HISTOGRAM),
    *[(f"{stat}_{kind}_won", pa.decimal128(24, 2)) for kind in ("deposit", "rent")
      for stat in ("mean", "p25", "median", "p75")],
])


def rows(path, columns):
    for batch in pq.ParquetFile(path).iter_batches(columns=columns):
        yield from batch.to_pylist()


def load_inputs(root, args):
    selections = (
        (regional.DATASET, args.price_run, (regional.SAMPLES, regional.BENCHMARKS)),
        (RENT_DATASET, args.rent_run, (LEDGER,)),
        (region.DATASET, args.region_run, (region.ADMIN_MASTER, LEGAL_MASTER, CROSSWALK)),
        (region.DATASET, args.sgis_run, (region.BOUNDARY_OUTPUT,)),
        (housing.DATASET, args.building_run,
         (housing.NAMES["building"], housing.NAMES["parcel"], housing.NAMES["registry"])),
    )
    files, evidence, manifests = {}, set(), []
    for dataset, run_id, names in selections:
        selected, paths, manifest, _ = reviewed_run(root, dataset, run_id, names)
        files.update(selected)
        evidence.update(paths)
        manifests.append(manifest)
    price_manifest, _, _, boundary_manifest, _ = manifests
    master = file_entry(files[region.ADMIN_MASTER], root)
    require(file_entry(files[LEDGER], root) in price_manifest["inputs"] and master in price_manifest["inputs"],
            "Price samples must reference the selected transaction and region runs")
    require(master in boundary_manifest["inputs"], "The boundaries must reference the selected region run")
    return files, [file_entry(path, root) for path in sorted(evidence)]


def geography(files):
    master = list(rows(files[region.ADMIN_MASTER], ["admin_dong_id", "handled_record_id", "reference_date"]))
    admins = {row["admin_dong_id"]: row["handled_record_id"] for row in master}
    editions = {row["reference_date"] for row in master}
    require(len(master) == len(admins) == 427 and len(editions) == 1 and None not in editions,
            "Expected the 427-dong Seoul master at one reference date")
    reference_date = next(iter(editions))
    boundaries = list(rows(files[region.BOUNDARY_OUTPUT], ["admin_dong_id", "admin_code_reference_date"]))
    require(len(boundaries) == len(admins) and {r["admin_dong_id"] for r in boundaries} == set(admins)
            and {r["admin_code_reference_date"] for r in boundaries} == editions,
            "Administrative boundary coverage or code edition differs from the master")
    names, jurisdictions = current.jurisdiction_index(
        admins, rows(files[LEGAL_MASTER], ["legal_dong_code", "sigungu_code", "eup_myeon_dong_name"]),
        rows(files[CROSSWALK], ["legal_dong_code", "admin_dong_id", "reference_date", "mapping_status"]),
        reference_date,
    )
    navigation = current.navigation_index(
        rows(files[housing.NAMES["building"]], [
            "building_mgmt_no", "admin_dong_id", "admin_reference_status", "reference_period"]),
        rows(files[housing.NAMES["parcel"]], [
            "building_mgmt_no", "parcel_key", "mapping_status", "reference_period"]),
        admins, reference_date.isoformat()[:7],
    )
    return admins, reference_date, names, jurisdictions, navigation


def current_detached_cohorts(path, period):
    registry = rows(path, [
        "housing_type", "building_role_code", "approval_date", "title_link_status", "reference_period",
        "legal_dong_code", "admin_reference_status", "admin_dong_id",
    ])
    cohorts = detached_cohorts(registry)
    require(cohorts and all(row["reference_period"] == period for cohort in cohorts.values() for row in cohort),
            "Expected detached building records from the selected geography month")
    return cohorts


def eligible_samples(path):
    included, periods = {}, set()
    columns = [
        "record_id", "handled_record_id", "source_transaction_id", "sample_status", "period",
        "contract_date", "sigungu_code", "housing_type", "rent_type", "contract_type", "deposit_won", "monthly_rent_won",
        "cancellation_status",
    ]
    for row in rows(path, columns):
        periods.add(row["period"])
        if row["sample_status"] == "INCLUDED":
            rid = row["record_id"]
            require(rid and rid not in included and row["contract_type"] == "NEW",
                    "Duplicate or non-new price sample")
            included[rid] = row
    require(included and None not in periods, "Missing valid price samples or periods")
    return included, periods


def assignment_rows(path, included, reference_date, version, names, jurisdictions, navigation, cohorts):
    fields = [
        "record_id", "handled_record_id", "sigungu_code", "legal_dong_name", "legal_dong_code", "parcel_key",
        "jibun", "contract_date", "contract_month", "build_year", "build_year_status", "housing_type", "rent_type",
        "deposit_won", "monthly_rent_won",
    ]
    for trade in rows(path, fields):
        rid = trade["record_id"]
        sample = included.pop(rid, None)
        if sample is None:
            continue
        require(trade["handled_record_id"] == sample["source_transaction_id"]
                and trade["contract_month"] == sample["period"]
                and trade["contract_date"] == sample["contract_date"]
                and all(trade[f] == sample[f] for f in ("sigungu_code", "housing_type", "rent_type", "deposit_won"))
                and (sample["rent_type"] == "JEONSE" or trade["monthly_rent_won"] == sample["monthly_rent_won"]),
                f"Transaction differs from the price sample: {rid}")
        legal, parcel, admin, method = current.assign_trade(trade, names, jurisdictions, navigation, cohorts)
        yield dict(
            handled_record_id=digest([DATASET, "assignment", rid, version]), record_id=rid,
            sample_id=sample["handled_record_id"], legal_dong_code=legal, parcel_key=parcel, admin_dong_id=admin,
            assignment_method=method, geography_reference_date=reference_date, data_version=version,
            build_year=trade["build_year"] if method == current.APPROVAL_YEAR_METHOD else None,
            **{f: sample[f] for f in ("sigungu_code", "period", "housing_type", "rent_type", "deposit_won",
                                      "monthly_rent_won", "cancellation_status")},
        )
    require(not included, "Some eligible price samples are missing from the transaction ledger")


def group_counts(records):
    return Counter((r["sigungu_code"], r["period"], r["housing_type"], r["rent_type"]) for r in records)


def validate(assignments, statistics, benchmarks, admins, periods, expected_count):
    results = {
        ASSIGNMENTS: validate_rows(
            assignments, primary_key=("record_id",), expected_count=expected_count,
            not_null=("handled_record_id", "sample_id", "assignment_method"),
            references={("admin_dong_id",): {(admin,) for admin in admins}}),
        STATISTICS: validate_rows(
            statistics, primary_key=("admin_dong_id", "period", "housing_type", "rent_type"),
            expected_count=len(admins) * len(periods) * len(current.HOUSING_TYPES) * len(current.RENT_TYPES)),
    }
    require(all(result["status"] == "PASS" for result in results.values()), f"Invalid output: {results}")
    by_district = {
        (r["region_code"], r["period"], r["housing_type"], r["rent_type"]): r["n"]
        for r in benchmarks if r["region_level"] == "SIGUNGU"
    }
    require(group_counts(assignments) == Counter(by_district), "Eligible samples differ from district benchmarks")
    assigned = group_counts(row for row in assignments if row["admin_dong_id"])
    unassigned = group_counts(row for row in assignments if not row["admin_dong_id"])
    calculated = Counter()
    for row in statistics:
        n = row["n"]
        jeonse = row["rent_type"] == "JEONSE"
        calculated[row["sigungu_code"], row["period"], row["housing_type"], row["rent_type"]] += n
        require(sum(b["n"] for b in row["deposit_histogram"]) == n
                and sum(b["n"] for b in row["rent_histogram"]) == (0 if jeonse else n)
                and (row["median_deposit_won"] is None) == (n == 0)
                and (row["median_rent_won"] is None) == (n == 0 or jeonse), "Invalid statistics or histogram")
    require(calculated == assigned and calculated + unassigned == Counter(by_district),
            "Assigned and unassigned transactions do not reconcile")
    return results


def run(args, run_id, root=DATA):
    root = root.resolve()
    stage = root / staging(DATASET, run_id)
    management = root / "validation" / DATASET / "handling/runs" / run_id
    pipeline_path = report_path(root, DATASET, run_id)
    pipeline = dict(dataset_id=DATASET, run_id=run_id, started_at=now_kst(), status="RUNNING")
    with lock(pipeline_path.parents[2]):
        require(not any(path.exists() for path in (stage, management, pipeline_path)), "Run already exists")
        write_json_atomic(pipeline_path, pipeline)
        try:
            pipeline["status"] = execute(args, run_id, root, stage, management)
        except Exception as exc:
            pipeline.update(status="FAILED", error_type=type(exc).__name__, error=str(exc))
            raise
        finally:
            pipeline["finished_at"] = now_kst()
            write_json_atomic(pipeline_path, pipeline)
    return pipeline


def execute(args, run_id, root, stage, management):
    files, entries = load_inputs(root, args)
    implementation = [
        file_entry(root / p, root) for p in (
            "handling/price/run_seoul_admin_dong_rent_stats.py", "handling/price/aggregate_seoul_rent_benchmarks.py",
            "integration/assign_rent_current_admin_dongs.py", "integration/enrich_rent.py",
            "integration/map_legal_admin_dongs.py", "integration/link_navigation_buildings.py",
            "integration/link_rent_parcels.py", TEST_PATH,
        )
    ]
    settings = dict(min_sample=args.min_sample, deposit_bin_won=args.deposit_bin_won, rent_bin_won=args.rent_bin_won)
    version = digest(dict(inputs=entries, implementation=implementation, settings=settings))
    context = dict(python=platform.python_version(), pyarrow=pa.__version__, data_version=version, settings=settings)
    if args.previous_run:
        previous = management.parent / token(args.previous_run)
        require(args.previous_run != run_id, "Use a distinct run ID for reproducibility")
        prior = read_json(previous / "manifest.json")
        require(prior["inputs"] == entries and read_json(previous / "run_context.json") == context,
                "Inputs, code, settings or environment changed")
        verify(root, prior["outputs"])

    test_status = "NOT_RUN"
    if args.run_tests:
        checked = subprocess.run([sys.executable, "-m", "pytest", "-q", str(root / TEST_PATH)],
                                 cwd=root.parent, check=False)
        test_status = "PASS" if checked.returncode == 0 else "FAIL"
        require(test_status == "PASS", "Unit tests failed")

    admins, reference_date, names, jurisdictions, navigation = geography(files)
    cohorts = current_detached_cohorts(files[housing.NAMES["registry"]], reference_date.isoformat()[:7])
    included, periods = eligible_samples(files[regional.SAMPLES])
    expected_count = len(included)
    assignments = list(assignment_rows(
        files[LEDGER], included, reference_date, version, names, jurisdictions, navigation, cohorts))
    del names, jurisdictions, navigation, cohorts
    grouped = list(current.aggregate(
        assignments, admins, periods, version, reference_date,
        args.min_sample, args.deposit_bin_won, args.rent_bin_won))
    statistics = [row for row, _ in grouped]
    benchmarks = rows(files[regional.BENCHMARKS], [
        "region_level", "region_code", "period", "housing_type", "rent_type", "n"])
    results = validate(assignments, statistics, benchmarks, admins, periods, expected_count)
    stage.mkdir(parents=True)
    for name, records, schema in ((ASSIGNMENTS, assignments, ASSIGNMENT_SCHEMA), (STATISTICS, statistics, STAT_SCHEMA)):
        table = pa.Table.from_pylist(records, schema=schema)
        pq.write_table(table, stage / name, compression="zstd")
        require(pq.read_table(stage / name).equals(table), f"Parquet round trip failed: {name}")
    del table
    verify(root, entries)

    def relative(path):
        return path.relative_to(root).as_posix()

    def edge(output, rid, source, sid, role):
        return dict(output_file=relative(stage / output), handled_record_id=rid, input_file=relative(source),
                    input_record_id=sid, relation_type=role)

    def lineage():
        for row in assignments:
            yield edge(ASSIGNMENTS, row["handled_record_id"], files[regional.SAMPLES], row["sample_id"], "PRICE_SAMPLE")
        for row, members in grouped:
            rid = row["handled_record_id"]
            yield edge(STATISTICS, rid, files[region.ADMIN_MASTER], admins[row["admin_dong_id"]], "REGION_SCOPE")
            for member in members:
                yield edge(STATISTICS, rid, stage / ASSIGNMENTS, member["handled_record_id"], "ASSIGNED_SAMPLE")

    report = generate_metadata(
        DATASET, run_id, [entry["path"] for entry in entries], [ASSIGNMENTS, STATISTICS],
        id_columns={relative(path): "handled_record_id" for path in (
            files[regional.SAMPLES], files[region.ADMIN_MASTER], stage / ASSIGNMENTS, stage / STATISTICS)},
        relations=lineage(), results=results, features={"ADMIN_DONG_RENT_STATS": [STATISTICS, ASSIGNMENTS]},
        actor=args.actor, previous_run=args.previous_run, pytest_status=test_status, root=root,
        definitions=[
            ("geography_reference_date", "행정동 코드 기준일로 과거 거래를 분류", "행정동 시세 비교"),
            ("build_year", "준공연도로 행정동을 추정한 거래에서 사용한 원천 거래의 준공연도", "배정 근거 확인"),
            ("assignment_method", "지번 없는 단독·다가구는 같은 법정동·연도에서 계약일까지 사용승인된 "
             "기준월 대장 후보의 행정동이 모두 같은 경우에만 준공연도로 배정", "현재 행정동 배정 근거 확인"),
            ("deposit_histogram", f"보증금 {args.deposit_bin_won:,}원 구간별 건수", "보증금 분포"),
            ("rent_histogram", f"실제 월세 {args.rent_bin_won:,}원 구간별 건수", "월세 분포"),
            ("sample_status", f"집계 건수 0은 EMPTY, {args.min_sample}건 미만은 INSUFFICIENT", "표본 상태"),
        ],
    )
    write_json_atomic(management / "run_context.json", context)
    mapped = [row for row in assignments if row["admin_dong_id"]]
    approval_year = Counter(row["rent_type"] for row in mapped if row["assignment_method"] == current.APPROVAL_YEAR_METHOD)
    write_json_atomic(management / "admin_dong_rent_audit.json", dict(
        geography_reference_date=reference_date.isoformat(), geography_basis="CURRENT_ADMIN_DONG",
        periods=sorted(periods), districts=len({admin[:5] for admin in admins}), admin_dongs=len(admins),
        admin_dongs_with_trades=len({row["admin_dong_id"] for row in mapped}),
        eligible_transactions=expected_count, assigned_transactions=len(mapped),
        unassigned_transactions=expected_count - len(mapped),
        approval_year_assigned_transactions=sum(approval_year.values()),
        approval_year_assigned_by_rent_type=dict(approval_year),
        assignment_dispositions=dict(Counter(row["assignment_method"] for row in assignments)),
        statistics_status=dict(Counter(row["sample_status"] for row in statistics)),
    ))
    if report["status"] == "FAIL":
        return "FAILED"
    return "PENDING_APPROVAL" if report["pytest_status"] == report["reproducibility"] == "PASS" else "PENDING_VALIDATION"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for source in ("price", "rent", "region", "sgis", "building"):
        parser.add_argument(f"--{source}-run", required=True)
    parser.add_argument("--actor", required=True)
    parser.add_argument("--run-id")
    parser.add_argument("--previous-run")
    parser.add_argument("--min-sample", type=int, default=30)
    parser.add_argument("--deposit-bin-won", type=int, default=5_000_000)
    parser.add_argument("--rent-bin-won", type=int, default=100_000)
    parser.add_argument("--run-tests", action="store_true")
    args = parser.parse_args()
    if not args.actor.strip() or min(args.min_sample, args.deposit_bin_won, args.rent_bin_won) <= 0:
        parser.error("Use a nonempty actor and positive sample/bin settings")
    run_id = token(args.run_id or new_run_id())
    report = run(args, run_id)
    print(f"{DATASET} {run_id}: {report['status']}")
    return int(report["status"] == "FAILED")


if __name__ == "__main__":
    raise SystemExit(main())
