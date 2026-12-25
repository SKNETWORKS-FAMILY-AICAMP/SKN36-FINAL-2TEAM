# Glue 5.0 offline wheel preparation

Scope: existing two pilot adapters, Linux x86_64 CPython 3.11. No AWS writes or starts. The worker source bundle remains unchanged. The host downloader selects binary wheel tags and freezes exact resolved versions and SHA256. This is a preliminary cross-platform artifact build, not runtime qualification. If host platform dependency markers cause missing wheels, resolve in the actual Glue Linux image instead; do not deploy an incomplete archive.

From PowerShell at repo root:

```powershell
python -m pytest data/tests/test_worker_wheels.py -q
$wheelDir = Join-Path $env:TEMP ("escapehome-glue-wheels-" + (Get-Date -Format yyyyMMddHHmmss))
python -m infra.glue.monthly_update.build_worker_wheels --output-dir $wheelDir
```

Requires Internet access to PyPI for wheel download (no AWS service calls). `packaging` is needed by the host builder. The first resolution includes existing direct application pins and ranges; `requirements.lock`, `wheel_manifest.json` and the wheel archive freeze exact versions and bytes. Preserve them together; do not re-resolve for each deployment.

Before any AWS deployment, verify native imports and actual offline dependency installation in the Glue 5 Docker image (large local download if not present). `--network none` isolates the test; no cloud credentials are mounted. The following assumes `$bundle` and `$sha` from the successful source bundle build. Pull the image separately if missing: `docker pull --platform linux/amd64 public.ecr.aws/glue/aws-glue-libs:5`. If Docker is unavailable, runtime qualification remains pending. No paid Glue run is needed for this smoke check.

```powershell
$tools = (Resolve-Path infra/glue/monthly_update).Path
docker run --rm --platform linux/amd64 --network none `
  --entrypoint /bin/bash `
  --mount "type=bind,source=$tools,target=/tool,readonly" `
  --mount "type=bind,source=$wheelDir,target=/wheelhouse,readonly" `
  --mount "type=bind,source=$bundle,target=/worker.zip,readonly" `
  -e "BUNDLE_SHA=$sha" `
  public.ecr.aws/glue/aws-glue-libs:5 -lc 'set -e; python3 -m venv /tmp/eh-runtime; /tmp/eh-runtime/bin/python -m pip install --no-index --require-hashes --find-links=/wheelhouse/wheels -r /wheelhouse/requirements.lock; /tmp/eh-runtime/bin/python -m pip check; /tmp/eh-runtime/bin/python /tool/check_worker_runtime.py --worker-bundle /worker.zip --worker-bundle-sha256 "$BUNDLE_SHA"'
```

Docker smoke check is not a managed Glue Job E2E test. It does not authorize live dispatch. Job-level library installation conflicts, IAM boundaries, S3 claim verification, checkpoint adoption, and actual adapter execution still require separate validation. Future Glue Spark 5.0 job settings: `--additional-python-modules` pointing to the immutable `.gluewheels.zip` artifact and `--python-modules-installer-option --no-index`. No new resources, uploads, IAM edits or scheduler deployment by these scripts. See AWS docs: https://docs.aws.amazon.com/glue/latest/dg/aws-glue-programming-python-libraries.html and https://docs.aws.amazon.com/glue/latest/dg/develop-local-docker-image.html.
