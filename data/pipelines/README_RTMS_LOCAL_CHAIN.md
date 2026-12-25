# RTMS local chain (#124)

This module composes the existing RTMS source replay, native enrichment, native parcel/regional/admin handlers, and candidate assembler. It does not implement new pricing algorithms. No API collection, S3 writes, Glue invocation, RDS writes, service approval, or global checkpoint advancement. It is not yet a deployed monthly worker.

## Reuse the December 24 run (default; no processors)

The supplied `data/configs/rtms_local_chain_reference.json` pins the explicit successful local runs reported on 2026-12-24. Keep the existing baseline/current/checkpoint variables and source/interim files. The command reads and verifies local evidence, including the native manifests, source selection, and assembly references. It does not re-download S3 data or verify the live remote source again. Its receipt is local review evidence only.

```powershell
python -m data.pipelines.run_rtms_local_chain `
  --baseline $obs --current $current --checkpoints $cp `
  --reference data/configs/rtms_local_chain_reference.json `
  --end-month 202611
```

Expected: `EXISTING_LOCAL_CHAIN_VERIFIED_PENDING_REVIEW`. Report under `data/storage/.runs/rtms_local_chain/<run_id>/report.json`. A hash mismatch blocks execution; restore exact original evidence rather than editing manifests.

## Future changed RTMS observation (explicit local execution)

Supply the correct reviewed baseline, current observation and candidate checkpoints, and last completed contract month. Keep the reference configuration pinned to a locally verified chain; update its reference editions only after review. This configuration does not imply that October 2026 reference files are current for later months.

```powershell
python -m data.pipelines.run_rtms_local_chain `
  --baseline $obs --current $current --checkpoints $cp `
  --reference data/configs/rtms_local_chain_reference.json `
  --end-month 202611 --execute-local `
  --reviewed-by "$env:USERNAME" --review-ref "Reviewed pinned RTMS references"
```

This example uses the already validated window: if its exact selected partition content matches the existing chain, no new processors execute. For a future window, pass the appropriate completed month explicitly. The runner fails closed when other changed dependencies affect the plan or any required source partition is missing. It requires the existing reference snapshots and their exact evidence, including the older native manifests. It only executes the RTMS path. Unmonitored sources and the fixed building/road CSV editions are not automatically refreshed.

On new content, the runner performs S3 read-only source verification, source replay, enrichment, parcel linkage, regional statistics, admin-dong statistics plus the required repeat, and regional assembly. It writes a stage receipt after each successful stage and before invoking a native handler. A failure preserves earlier results and a diagnostic receipt. Automatic stage-level resume is not implemented; review the receipt and use existing stage interfaces before retrying. Do not rerun the whole chain blindly. A local lock prevents concurrent invocations of this runner, not arbitrary external scripts. No new infrastructure is created.

After a new successful run, `next_reference` in the receipt records new IDs for review; it does not replace the supplied reference file or advance global state. The parcel and regional steps still require independent reproducibility review. Existing assembly quality gates, safety exclusions, and separate approval are unchanged.

Tests: `python -m pytest data/tests/test_run_rtms_local_chain.py -q`. These tests use fixture and mocked orchestration data, not real S3 or production Parquet files. The new wrapper must still be verified in the user environment. Python 3.11 syntax compatible; existing native local runtime requirements apply.
