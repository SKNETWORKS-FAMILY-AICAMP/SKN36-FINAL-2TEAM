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
the utility verifies and reuses it. Without explicit `--replace-from` it
never updates a different existing job definition, and never retries a failed creation. Preserve `deployment.json`,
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

## In-place reviewed source revision

The default deployment still refuses a different existing job definition.
`--replace-from <previous deployment.json>` permits a code-only update to the
same Glue job, preserving the owner, buckets, role, wheels, worker type/count,
timeout, retries and concurrency. Use the actual previously verified local
contract; never reconstruct it from a changed live job. This mode requires no
active or queued Glue run and is disabled on the first day of the KST month.
Run under an exclusive operator maintenance window; prevent other operators
from submitting or modifying the job during the update. Glue does not expose
an atomic compare-and-swap for the job definition. The old definition and
assets are verified, the new content-addressed assets are verified, and the
existing job is read again just before replacement. Old assets are retained.
A failed or ambiguous update is not retried automatically.

Build from a clean worktree of the reviewed commit, not a dirty working tree
with local preprocessing changes. Use the existing verified wheel directory.
For the law candidate path, apply the reviewed execution-role policy and
`glue_law_candidate_access.json` to the existing respective roles. Check that
no broader existing permission or bucket policy permits overwrites. Adding a
scoped allow does not revoke earlier permissions. This still requires a real
managed Glue run to qualify runtime/capacity and IAM. No new job is created in
replacement mode and no compute is started.

After successful replacement, use `run_scheduled_review rotate` as documented
in `README_MONTHLY_INTEGRATION.md`. Until both environment pins are updated,
old scheduled states fail the deployment drift check rather than start a job.
