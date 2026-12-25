# GitHub Actions monthly review (#124)

The public repository's protected `dev` branch and `data-pipeline` environment
are required. Configure selected deployment branches to `dev` only, required
reviewers, prevent self-review and administrator bypass where supported. No PR
trigger. No persistent AWS access keys, API keys, report artifacts, or raw data in
GitHub. Pin the three actions to immutable commit SHAs. Dependencies reuse the exact Linux CPython 3.11 hash lock from the already
verified RTMS wheel build. Copy `requirements.lock` from that build to
`infra/glue/monthly_update/requirements_coordinator.lock` before committing.
The lock contains package versions and hashes, not credentials. The workflow
fails closed if the matching wheel bytes cannot be obtained.

The AWS role `EscapeHomeGitHubDataPipelineRole` receives only the supplied
`github_review_policy.json` for this phase. It can read the approved source
prefixes needed for S3 metadata verification (S3 HeadObject uses GetObject),
read pinned review/deployment state, verify one Glue Job, and conditionally
write a private review report. It cannot collect, write raw objects, start
Glue, publish candidates or load RDS. Do not add broad managed policies.

From local PowerShell, seed with the already reviewed baseline/checkpoints
and actual deployment contract. Use existing operator credentials, not the
GitHub role. These are candidate review inputs, not applied service state.

```powershell
python -m data.pipelines.run_scheduled_review seed --baseline $obs --checkpoints $cp --deployment (Join-Path $deployDir 'deployment.json')
aws iam put-role-policy --region ap-northeast-2 --role-name EscapeHomeGitHubDataPipelineRole --policy-name EscapeHomeScheduledReview --policy-document file://infra/glue/monthly_update/github_review_policy.json
```

Copy the printed `DATA_PIPELINE_STATE_SHA256` to Settings > Environments >
data-pipeline > Environment variables. A state change requires explicitly
seeding a new immutable document and updating this pin. Do not point to a
mutable latest object. State lives at `control/coordinator/state/<sha>.json`
in the existing private processed bucket, not the public repository.

Commit the workflow/module/test/policy/readme/hash lock and merge only after team review.
The workflow file must be in default `dev` for scheduled or manual runs.
Run Actions > Data monthly review > Run workflow > dev, approve environment.
Expected: REVIEW REPORT STORED: PASS; zero collectors, Glue starts, RDS writes.
Each run uses a new private key
`control/coordinator/reviews/YYYY-MM/<GITHUB_RUN_ID>-<GITHUB_RUN_ATTEMPT>.json`.
Only counts are printed. Operator may download the report privately and use
its exact `current` object for existing reviewed collection/dispatch workflow
(subject to live verification and existing monthly window). The report is not
an approval and cannot authorize a Glue start by itself.

The schedule moved to `data-monthly-execution.yml` (see README_SCHEDULED_EXECUTION.md); this read-only workflow remains available on demand. Required environment review means the job waits for approval. Existing EventBridge SNS monthly reminder
remains the separate notification. The runner does not start a paid Glue job
or use new compute resources. S3 requests and small review objects incur
normal usage. The automatic observation path does not collect data: actual
reviewed collection, execution permissions, full handler coverage, managed
Glue E2E, alert delivery and data approvals are still separate steps. No
workflow permissions or AWS configuration changes are performed by the patch.
