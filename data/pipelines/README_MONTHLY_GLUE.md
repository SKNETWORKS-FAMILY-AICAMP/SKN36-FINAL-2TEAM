# #124 — Monthly Glue dispatch guard

The offline CLI `python -m data.pipelines.run_monthly_glue_batch --baseline ... --current ... --checkpoints ...` never connects to AWS. It recomputes the existing batch plan, returns 0 proposed Glue starts if no direct task is ready, and does not treat unmonitored sources as unchanged. Only two direct pilot adapters are wired; pending downstream tasks remain visible.

The `dispatch()` integration function is intentionally not exposed by the CLI until the worker and IAM policy are deployed. It verifies the scheduled KST day, the exact monthly collection claim and result in S3, the post-collection observation digest, fresh raw observations and exact inputs before claiming `control/update_batches/monthly/YYYY-MM/glue_claim.json` with `IfNoneMatch=*`. The fixed job name is `escapehome-monthly-update`. The independently reviewed `expected_deployment` contract must match the deployed job (Glue 5.0, Python 3, G.1X × 2, 10-minute timeout, explicit private connection, reviewed role, immutable bootstrap/bundle/wheel/bucket arguments and no mutable defaults). Retries and queuing must be disabled, maximum concurrent runs must be 1, and the Glue client must use `Config(retries={'total_max_attempts': 1, 'mode': 'standard'})`. The claim is never removed or reset automatically. A timeout may mean Glue actually started; inspect the job history before deciding on operator recovery. A success receipt means submission only, not ETL completion. No RDS or service approval.

Future deployment must restrict `glue:StartJobRun` to the guarded dispatcher and the one job, prevent deletion/replacement of control receipts, make the worker verify the claim and exact input identity, enforce worker resource/timeout limits, verify output and persist completion separately, and configure the monthly scheduler. No AWS job, scheduler, or IAM resources are created by this package. Direct console/API starts outside the guard are not controlled by this module.

`run_monthly_update_collection.py` is replaced only to extend its existing conditional-write helper's key allowlist to `glue_claim.json` and `glue_result.json`.

Tests: `python -m pytest data/tests/test_run_monthly_glue_batch.py data/tests/test_run_monthly_update_collection.py -q` (mocked clients only).

The guard does not itself establish artifact immutability, role permissions, VPC routing, or the actual Glue runtime. These must be verified independently before deployment. The contract is mandatory for live dispatch and is never inferred from the current job settings.
