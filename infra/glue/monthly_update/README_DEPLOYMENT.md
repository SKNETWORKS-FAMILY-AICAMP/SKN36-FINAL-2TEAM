# S3-only monthly Glue deployment (#124)

The project VPC/connection is absent in the inspected account/region. RDS is
out of scope for now. The combined RTMS profile supports an explicitly empty
`connections` list and AWS-managed network execution. The legacy pilot still
requires its reviewed private connection. No new VPC, endpoint, NAT, bucket,
IAM role, scheduler, or Glue run is created by this deployment utility.

Prerequisites: corrected S3 role policy, local AWS credentials with permission
to verify the existing buckets, upload the reviewed code/runtime artifacts,
create/read the Glue definition and pass the exact Glue service role. Both
buckets must have the same expected owner, be in ap-northeast-2, block public
access and use SSE-S3. For SSE-KMS, stop and review KMS grants first. Existing
AWSGlueServiceRole managed permissions cover the dedicated
`aws-glue-temp/monthly-update/` temporary prefix; verify effective policy and
bucket restrictions before any live execution. Temp object lifecycle and
CloudWatch retention still need an explicit operating policy.

Reuse the exact Linux wheel directory already smoke-tested (including its
wheel archive, manifest and lock). Do not redownload packages. A new source
bundle is required after code changes. The utility verifies local wheel hashes,
builds the final code package once, saves the deployment contract and Glue API
request in a new local directory outside the repository, and uses conditional
S3 writes. The three artifact URI paths include their exact SHA256; remote
checksums are verified before creating the job and again before reviewed dispatch.
The Glue role has read-only access to these deployment artifacts under the
previously corrected inline policy. Operator permissions and bucket policy must
also prevent overwrite/delete after review. No blanket IAM changes are made.

```powershell
$deployDir = Join-Path $env:TEMP ("escapehome-monthly-deploy-" + (Get-Date -Format yyyyMMddHHmmss))
python -m infra.glue.monthly_update.deploy_monthly_job `
    --owner 391891727266 `
    --raw-bucket escapehome-raw-391891727266-ap-northeast-2-an `
    --processed-bucket escapehome-processed-391891727266-ap-northeast-2-an `
    --wheel-dir $rtmsWheelDir --output-dir $deployDir --deploy
```

Omit `--deploy` for an offline plan. If the existing job is exactly the same,
the utility verifies and reuses it. It never overwrites an existing different
job definition or retries a failed creation. Preserve `deployment.json`,
`job_definition.json`, the local bundle and `deployment_receipt.json`. These
are local deployment records, not service approval or proof of execution.
The default 2 G.1X worker/10-minute/no retry/one concurrent run configuration is
retained. Creating a job definition does not start compute; S3 asset storage
and API requests are billable. The RTMS chain uses native Python/Arrow on the
driver, not distributed Spark, and its actual resource envelope is unverified.

Do not start the job manually: the reviewed monthly dispatch requires a bound
claim. It only starts on the monthly schedule when there are changed supported
inputs and the independent review gate passes. Managed Glue execution, effective
IAM permissions, remote asset immutability, scheduler, alerts, other dataset
handlers, and independently reviewed service releases remain unverified or
incomplete. No RDS writes are enabled.
