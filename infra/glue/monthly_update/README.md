# Monthly Glue worker packaging (pilot, no deployment)

Build from the exact local working tree after reviewing the code and approved registry configuration. The allowlist includes only the files required for the two direct ETL adapters and their existing dependencies. No `.env`, raw/interim/processed storage, validation records, GTFS, lighting, raw CCTV/bell files, DB scripts or AWS credentials are included. The package SHA256 binds all file contents. The allowlist and registry still require a human code/config review before deployment.

From repo root (PowerShell):

```powershell
python -m pytest data/tests/test_monthly_worker_bundle.py -q
$bundle = Join-Path $env:TEMP ("escapehome-worker-source-" + (Get-Date -Format yyyyMMddHHmmss) + ".zip")
python -m infra.glue.monthly_update.build_worker_bundle --output $bundle
$sha = (Get-FileHash -Path $bundle -Algorithm SHA256).Hash.ToLowerInvariant()
python infra/glue/monthly_update/worker_bootstrap.py --worker-bundle $bundle --worker-bundle-sha256 $sha --check-only
```

The isolated import/config check executes no collectors, no processing and no AWS clients. Local Python/dependency success and the Python 3.11 syntax gate are not proof of Glue compatibility. Existing Glue 5.0 uses Python 3.11. The actual runtime needs verified Linux-compatible, pinned dependencies, including boto3/botocore with conditional PUT support, pyarrow, openpyxl, requests, python-dotenv and PyYAML (plus transitives). For private networking, prepare offline wheels compatible with Glue; do not rely on runtime PyPI access. Do not start a paid job merely to check imports. Do not deploy the bootstrap before the package, runtime dependency set, IAM boundaries, live dispatcher and checkpoint adoption are reviewed. Future deployment should pin the bundle SHA and trusted bootstrap location in non-overridable job arguments, use a localized code ZIP (`--extra-files`) and pass the expected raw/processed buckets and owner as trusted job arguments; use existing immutable claim arguments for actual execution. No scheduler, job, IAM or S3 change is made by this builder.

Scope: two direct adapters only (base_rate_history and public_rental_notices), remaining DAG nodes blocked pending adapters. Monthly execution only, no service-request Glue starts, no DB writes. No runtime dependencies are downloaded by this script.
