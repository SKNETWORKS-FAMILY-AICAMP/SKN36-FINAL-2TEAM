# Monthly execution through GitHub Actions (#124)

This is the **execution** workflow, separate from the read-only OIDC role and
manual `Data monthly review` workflow. The schedule moves to `Data monthly
execution` (first day, 06:00 Asia/Seoul); the existing EventBridge reminder stays.
The protected environment approval authorizes the fixed API collection set.
No AWS access keys, private input files or provider responses are committed.

## One-time configuration

Create GitHub Environment `data-pipeline-execute` **before** granting the role:
select required reviewers (an authorized team reviewer), prevent self-review
and administrator bypass where supported, and restrict deployment branches to
`dev` only. Do not use an unprotected environment. Copy the existing
`DATA_PIPELINE_STATE_SHA256` variable into this new environment. Add the six
provider secrets from the already configured local environment: `ECOS_API_KEY`,
`PUBLIC_DATA_API_KEY`, `LAW_API_OC`, `CULTURE_API_KEY`, `CULTURE_API_URL`,
`MOLIT_API_KEY`. Do not paste them in logs or commit .env.

Use local operator credentials and existing OIDC provider. These commands create
an IAM role, not a new paid compute resource. The review-only role is unchanged.

```powershell
aws iam create-role --region ap-northeast-2 --role-name EscapeHomeGitHubDataExecutionRole --assume-role-policy-document file://infra/glue/monthly_update/github_execution_trust.json --max-session-duration 14400
aws iam put-role-policy --region ap-northeast-2 --role-name EscapeHomeGitHubDataExecutionRole --policy-name EscapeHomeMonthlyExecution --policy-document file://infra/glue/monthly_update/github_execution_policy.json
aws iam put-role-policy --region ap-northeast-2 --role-name AWSGlueServiceRole-EscapeHome --policy-name EscapeHomeGlueRawBucketChecks --policy-document file://infra/glue/monthly_update/glue_raw_bucket_checks.json
```

The existing Glue worker calls `storage_client()` and needs the last two raw
bucket privacy/encryption read actions. The execution role writes only the 14
approved API source prefixes and exact control receipts, with conditional PUTs,
and can submit only the existing monthly job. It cannot publish candidates,
delete objects, create jobs, deploy IAM, or load RDS. An IAM StartJobRun grant
is not an independent enforcement of monthly frequency: the existing reviewed
claim guard is the application enforcement. Protect the trusted workflow/branch,
review permissions, and do not start the job manually outside the guard.

`culture_lazy_import.patch` is an application patch, not a dependency update:
apply it to move pandas inside the legacy quality-inspection function. The
snapshot adapter uses `collect_facilities`, not that function. This allows the
already hash-locked coordinator dependency set to be reused. Do not commit the
patch file itself. Normal interactive collector quality inspection still needs
pandas. The patch is based on the merged dev source at the time of this change.

## Monthly collection (14 API sources)

After merge into default dev, the scheduled run requests environment approval.
It verifies the existing immutable deployment and pinned state, all approved
source statuses, all six required API settings, and the KST monthly window.
It calls the existing collectors serially for only missing monthly snapshots.
A direct-source batch also reserves the legacy pilot claim, preventing the old
pilot command from running concurrently. Do not mix the old pilot or separate
reviewed collection commands with this workflow. A partial failure, timeout or
ambiguous claim requires operator review, not a forced rerun. The successful
run prints `PRIVATE REPORT KEY` and saves the actual current observation and
collection receipt in private S3. The public log does not include provider data.

14/40 sources are connected to scheduled execution: two direct sources, two
legal API sources, rental laws, five culture APIs, and four RTMS APIs. The five
file-download adapters (crime, bus stops, legal codes, medical, shops) remain
separate manual collection, and the other 21 require source-specific work or
approval. Security lights/street lights and other restricted inputs remain
excluded. This does not implement missing ETL adapters or promote service data.
The first eligible day after the December 25, 2026 development is January 1,
2027 at 06:00 KST. Do not modify the clock or schedule to force a paid test.

## Reviewed dispatch (same month)

Review the actual collection report privately first (copy its key from the run):

```powershell
$reportKey = Read-Host 'PRIVATE REPORT KEY'
$stateSha = 'b229fa18d6c3e581e1669058597e22ee2caa15db37451bab40adf1fd33daad62'
$privateReport = Join-Path $env:TEMP 'escapehome-monthly-collection-review.json'
aws s3api get-object --region ap-northeast-2 --bucket escapehome-processed-391891727266-ap-northeast-2-an --expected-bucket-owner 391891727266 --key $reportKey $privateReport
```

Keep this report outside the public repository. Inspect the current snapshot,
collection outcomes, actual source rights and reference editions. Prepare a
private dispatch pin **only after review**. Direct-only explicitly excludes
RTMS, for example if the fixed reference editions or capacity are not qualified:

```powershell
python -m data.pipelines.run_scheduled_execution prepare-dispatch --state-sha256 $stateSha --report-key $reportKey --reviewed-by 'actual reviewer' --review-ref 'actual review evidence' --direct-only
```

For RTMS, omit `--direct-only` and pass `--reference-sha256` for the applicable
approved reference manifest, `--storage-review-ref` for actual derivative
storage review, and `--prior-replay <actual previous report.json>` or both
`--prior-candidate-key` and `--prior-candidate-sha256`. The command computes
the previous completed month from the real calendar. The October references
and road export must not be assumed current. The existing G.1X x2 / 10-minute
managed Glue workload envelope has not been qualified for RTMS; do not
authorize that chain merely because Docker imports passed.

`prepare-dispatch` writes an immutable operator-owned private S3 object and
prints `DATA_PIPELINE_DISPATCH_SHA256`. In Actions > Data monthly execution >
Run workflow > dev, choose `dispatch` and paste only that SHA in
`dispatch_sha256`, then approve the execution environment. The runner verifies
the exact private report/state, reobserves live inputs, and delegates to the
existing combined monthly claim guard. Unchanged work results in 0 Glue starts;
ready work in at most one job submission. `GLUE_SUBMITTED_NOT_COMPLETED` is a
submission receipt, not success. No automatic Glue retry or new job definition.

Use the existing `run_monthly_update --adopt-month` path with the exact original
baseline/checkpoints after verified worker success, then explicitly reseed and
update both environment state variables as appropriate. The current patch does
not advance the global baseline, promote service data, or automate adoption.
The existing deployment/code bundle remains pinned: no re-upload needed for
these coordinator changes, because the combined claim and worker interfaces
are unchanged. New GitHub roles, secrets, scheduled API calls, managed Glue
execution and runtime capacity have not been live-tested by these unit tests.

## Reviewed rental-law ETL extension

After deploying a newly reviewed worker bundle that contains the rental-law
candidate adapter, and reseeding both environments with its actual deployment
contract, the existing `prepare-dispatch` command accepts an optional
`--law-storage-review-ref <actual evidence>` argument. For later months also pass
`--law-prior-candidate-key` and `--law-prior-candidate-sha256` from verified adoption.
If the option is omitted, law remains pending. `--direct-only` still means no RTMS;
the law option is independent. The role policy adds read-only access to the exact
rental-law candidate prefix for prior-pin verification. No new job is created.
The old deployed bundle is intentionally blocked for law claims. Do not apply a
new law dispatch until all changes are deployed and permissions reviewed. The
existing worker's 10-minute runtime envelope is still unqualified. Full legal RAG,
conversion/brokerage rules, geography, housing, amenities, transport, safety and
regional assembly remain separate uncompleted ETL connections. Existing local
preprocessor modifications are not included in this patch.

The integrated routing, explicit local reviewed batch and operator-only
`rotate`/`adopt` state transitions are documented in
[README_MONTHLY_INTEGRATION.md](README_MONTHLY_INTEGRATION.md). The new worker
must be deployed before requesting the law candidate path. The monthly
execution workflow still collects first and submits only a separately reviewed
claim; local review tasks are not silently promoted or submitted as extra Glue
jobs.
