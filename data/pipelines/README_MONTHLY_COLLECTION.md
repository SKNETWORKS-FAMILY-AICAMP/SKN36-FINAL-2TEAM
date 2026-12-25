# Monthly raw collection coordinator (#121, Phase 17)

Python 3.12+. Uses the existing Phase 1–16 registries, S3 client, and audited immutable raw manifests. No database writes, preprocessing, service promotion, resource creation or scheduler deployment. Do not run December's full collection again merely to test this module.

## Verify without re-collection

```powershell
python -m pytest data/tests/test_monthly_collection.py data/tests/test_audit_raw_backfill.py -q
python -m data.pipelines.run_monthly_collection plan --period 202701 --report "C:\dev\monthly_collection_plan_202701.json"
python -m data.pipelines.run_monthly_collection check --period 202701 --report "C:\dev\monthly_collection_check_202701.json"
```

* `plan` reads local registry/environment presence only (no network). Eligibility follows the current approval policy. Fixed-edition PDFs, deferred/unverified/catalog-only sources, diagnostic queries, on-demand fares, restricted and project-excluded sources are not scheduled.
* `check` is read-only against S3. It validates the prior raw manifests and object size/SHA-256 via HEAD, with no source requests, raw-object downloads or S3 writes. It may incur normal S3 metadata request charges. `BASELINE_READY` means all comparable units have a baseline; `PARTIAL_BASELINE` and `FIRST_SNAPSHOT` are informational, not failures. The nationally packaged stores and medical files have distinct dataset IDs from the existing Seoul CSV / hospital and pharmacy originals. Do not compare their hashes as if they were the same artifact. The previous mixed housing-type `molit_rent` archive is not treated as a comparable per-type API CSV baseline.
* Every report uses a new path (exclusive create). Reuse the existing AWS CLI login/profile and project `.env`; do not copy credentials into the report or Git.

## Production invocation (not deployed)

The execution mode only accepts the current KST month. Run one coordinator at a time. For a January 2027 invocation, RTMS targets October–December 2026. The proposed first monthly execution is January 22, 2027 at 03:00 KST, subject to scheduler configuration; the first run is not scheduled by this patch.

```powershell
$period = [System.DateTimeOffset]::UtcNow.ToOffset([TimeSpan]::FromHours(9)).ToString('yyyyMM')
$stamp = Get-Date -Format 'yyyyMMdd-HHmmss'
python -m data.pipelines.run_monthly_collection run --period $period --all-ready --allow-large --report "C:\dev\monthly-$period-$stamp.json"
```

`--dataset` can select specific datasets instead of `--all-ready`; large files require explicit `--allow-large`. Unapproved sources remain blocked by the child adapter, even if manually selected. Any missing required environment variables are recorded; independent sources continue after individual failures, with a nonzero final exit code on failure/skipped execution.

## Change and retry semantics

1. Verify previous committed raw manifests created before the start of the KST target month. For RTMS compare each target month individually; for public rental notices use the validated `items_sha256` from the native manifest rather than the timestamped envelope; otherwise compare content SHA-256 (multiple files: filename/hash/size identity). A different byte order or encoding can legitimately trigger a conservative change. Never infer unchanged content from a file name or a source's typical publication cadence.
2. Reuse the existing approved collectors and immutable S3 storage. Verify each committed output manifest, source evidence and object checksum. A new baseline is a change. Same-content objects are reused when the key is identical; a changed filename may still produce a new key. Public rental notice snapshots can have different raw bytes despite identical semantic content.
3. Write a success-only immutable checkpoint `raw/_monthly/YYYYMM/<dataset_id>.json`. `UPDATED` includes `changed_units`; `UNCHANGED` has an empty list. `ALREADY_COMPLETED` replays the original outcome, manifest key and changed units without recollecting. The downstream consumer must deduplicate events by manifest key and unit, and must honor its own validation/promotion gates. No downstream execution is implemented here.
4. Failures do not publish success checkpoints or delete prior data. Retry the same period with a new report name. A same-month raw manifest without a checkpoint does not suppress the change event on retry. A success checkpoint is never overwritten. This is not a distributed lock: concurrent coordinators can duplicate source requests and race on the immutable checkpoint; configure single concurrency in the deployment step.

## Limits and cost controls

This is post-collection content/semantic change detection, not a verified conditional download implementation across months. Official portal download metadata is not yet proven reliable enough for an unconditional skip. Large files can therefore be downloaded once per scheduled month even if unchanged, and API snapshots are queried once per successful month. Re-running a completed month skips collection entirely. Source cycles are displayed for future pre-download conditional checks; OSM remains excluded from regular downloads until its full automatic collector is validated, despite the validated local PBF. The checkpoint prefix must be covered by the runtime role's least-privilege S3 GET/HEAD/PUT/list policies. EventBridge, runtime role/concurrency, Secrets Manager, logging, and conditional source-version probes are later deployment/integration work. The runner does not remove old snapshots or decide retention. Do not interpret raw validation as service eligibility.
