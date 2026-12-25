# RTMS cloud-reference compute profile (#124)

A fresh-workspace compute path composes the existing replay, enrichment, parcel
link, regional rent and administrative-dong handlers. It restores the approved
content-addressed reference inventory from S3 and verifies all downloaded bytes.
It no longer needs the old local rental or assembly output directories to process
new RTMS input. The previous successful source-selection receipt is still needed
as an explicit trusted comparison input, not as a global applied checkpoint.

The standalone compute path does not dispatch Glue. The combined monthly
RTMS profile now supports a separate reviewed claim; the legacy pilot
dispatcher remains isolated. Do not use a disposable workspace without the
explicit aggregate publication and retention review.
By default there are no collectors, S3 writes, RDS writes, service promotions,
checkpoint advances, or Glue starts in this entrypoint. An explicit storage
mode can commit only the verified derived aggregate and metadata to S3.

## Build once, verify source package (PowerShell)

```powershell
$rtmsBundle = Join-Path $env:TEMP ("escapehome-rtms-" + (Get-Date -Format yyyyMMddHHmmss) + ".zip")
python -m infra.glue.monthly_update.build_worker_bundle --profile rtms --output $rtmsBundle
$rtmsSha = (Get-FileHash $rtmsBundle -Algorithm SHA256).Hash.ToLowerInvariant()
python infra/glue/monthly_update/worker_bootstrap.py --profile rtms --worker-bundle $rtmsBundle --worker-bundle-sha256 $rtmsSha --check-only
```

The code-only profile has 84 explicit members (excluding its manifest). The old
48-file pilot profile and its default API remain separate. The extra native
runtime dependencies are in `infra/glue/monthly_update/requirements_rtms_worker.in`;
use `build_worker_wheels --requirements <that file> --output-dir <new dir>` to
resolve the expanded Linux CPython 3.11 wheels, then verify the exact code and
wheel bundles on the official Glue 5.0 container using
`check_worker_runtime --profile rtms`. The actual expanded native runtime and
resource envelope have not been validated by the fixture tests. Do not start
Glue just for an import smoke check.

## Existing window: do not reprocess

The 2026-12-24 operator-provided compute reference manifest is
`processed/references/rtms/manifests/2f9c7cc7014384bb11a2db6e642dbb0a988b8e8f94ab5764545062b3077d4307.json`.
Its canonical digest is the filename stem. The exact previous replay receipt is
`data/storage/.runs/rtms_source_replay/20261224T125550_d3d8/report.json`. No need
to restore 1.19 GB or rerun the existing November 2026 window. A read-only plan
is available, but it will verify live S3 metadata and should not be repeated
solely to validate already verified input:

```powershell
python -m data.pipelines.run_rtms_cloud_compute `
    --baseline $obs --current $current --checkpoints $cp `
    --prior-replay data/storage/.runs/rtms_source_replay/20261224T125550_d3d8/report.json `
    --end-month 202611 `
    --reference-sha256 2f9c7cc7014384bb11a2db6e642dbb0a988b8e8f94ab5764545062b3077d4307
```

It compares all 48 selected partition identities to the trusted previous
receipt. The same content is a no-op even if manifest timestamps changed.
Missing/incomplete partitions, a stale observation, changed reference
prerequisites or a malformed manifest fail closed.

For future changed windows, extract the reviewed package into a **new**
persistent directory with `worker_bootstrap --profile rtms --workspace <path>`.
Use absolute paths to the trusted baseline/current/checkpoint/prior-replay
files. Use separately established AWS credentials/environment from the caller
(no credential files in the package), and run the compute module with
`--execute --reviewed-by <name> --review-ref <actual input review evidence>`.
Use only a current, complete trailing-12-month selection. Do not assume the
fixed October building/road references or legal-code date are suitable for
subsequent months. The runner checks observed changes in non-RTMS ancestors,
but unobserved reference sources still need manual edition review. Review the
entire inventory's source and derivative rights independently; storing the
manifest and a reviewer string is not independent rights verification.

Stage reports are persisted under `storage/.runs/rtms_cloud_compute/`. A changed
window runs the actual native tests and repeats only admin statistics for the
existing reproducibility gate. The prior parcel and regional output remains
pending independent reproducibility review. On failure preserve the workspace
and inspect the exact stage, rather than blindly restoring and reprocessing.

## Persist a future changed aggregate

After actual review of the exact new source window, reference edition and derived
aggregate storage rights, add `--store-candidate --storage-review-ref <actual
evidence>` to the existing explicit `--execute` invocation. No-op windows do not
restore, compute or publish. The native admin repeat must pass, all three native
control documents and bindings must match, the final aggregate must match its
manifest hash, exact schema and 427 x 12 x 4 x 2 grid, and source selection is
rechecked before publication. The immutable `processed/candidates/price/admin_dong_rent_stats/`
object and manifest are committed and read back. A partial/uncertain write requires
operator review, never a blind re-computation. This is not a new resource or job.

The candidate manifest retains the selected 48 partition references, reference
inventory hash, native control/input/output hashes and quality flags, aggregate
key and a minimal prior replay selection. A subsequent run can use
`--prior-candidate-key <exact-manifest-key> --prior-candidate-sha256 <canonical-digest>`
instead of a local `--prior-replay` file. The remote manifest and aggregate are
verified before using its selection. No applied/global or service checkpoint is
advanced. Do not replace the existing regional candidate index until independently
reviewed. The older regional-assembly candidate format is not accepted as this
new prior-replay manifest format.

Transaction rows, assignments, enriched ledgers and full record-level lineage
are not stored by this option. The original workspace must be retained for
independent audit until a separately approved retention strategy exists. The
manifest is not a replacement for those files. Fixture tests cover immutable
publication, prior pins, tampering, missing review and no-op windows; they do not
qualify the actual managed Glue runtime or prove aggregate storage rights.

Remaining integration: approved row-level audit retention or reproducible
independent audit strategy, regional assembly integration, source/task checkpoint
adoption, the single monthly dispatcher and scheduler/alerts. No service approval
or paid job is enabled by this patch. Keep the current 202611 candidate unchanged.
The validated Docker dependency set can be reused; rebuild the code ZIP from the
final integration commit before deployment, not for every intermediate change.

## Monthly integration

The RTMS profile now accepts the separately reviewed combined monthly claim via
`run_monthly_glue_worker` and uses the same shared Glue claim as the direct
pilot. See `README_MONTHLY_UPDATE.md` for the exact contract and restrictions.
The old local persistent workspace path still exists. Managed Glue uses a
disposable workspace and persists only the explicitly reviewed aggregate and
bounded evidence; complete lineage retention is unresolved. No job is deployed
by this change. Rebuild the final bundle only once the remaining deployment
and runtime scope is settled.
