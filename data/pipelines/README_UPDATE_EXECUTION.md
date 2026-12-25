# #124: Direct candidate batch preparation

Python 3.12+. Requires the existing plan_update_batch and patched bind_update_checkpoints modules.
The raw observation and candidate checkpoint are deliberately different states.

## Offline planning (no AWS connection)

```powershell
$obs = 'data/storage/.runs/update_planning/20261224T101654_f744/raw_observation.json'
$cp = 'data/storage/.runs/update_checkpoints/20261224T102313_2479/candidate_checkpoints.json'
python -m data.pipelines.run_update_batch --baseline $obs --current $obs --checkpoints $cp
```

For a genuine new raw observation, use its path as `--current`. Keep the previous
observation and checkpoints; do not advance them just because a collection ran.
A distinct fingerprint of the newest observed raw commit must be newly observed
relative to the supplied baseline and newer than the bound checkpoint. A later
manifest repeating identical content is not an update. Previously observed but
unapplied newest input (`UNAPPLIED_BASELINE_SNAPSHOT_REVIEW`) requires review;
never force a stale or historical backfill as an update. Commit order alone is
not proof of data reference-period freshness. A new `collect` manifest is also
required at execution preflight. Ambiguous newest commits fail closed.

## Explicit local execution

Append `--execute-local` to the command using a genuine new observation. The
runner revalidates the prior candidate binding, current storage approval,
exact new raw manifest and object checksum; it uses existing S3 raw ETL pilot
adapters for base_rate_history and public_rental_notices in isolated directories.
No source collection, S3 PUT, Glue, RDS or service approval occurs here. Local
preparation reports are not applied checkpoints. Each run writes an immutable
plan and a local execution report under storage/.runs/update_execution.
The processing result is prepared locally only; publication and durable resume
will be implemented separately. This is a partial execution scope: impacted
unimplemented downstream tasks are reported, not marked successful. Do not
advance an observation watermark or replace the candidate index from this report.

Unit tests mock remote checks and adapter execution. Real new-input execution
and AWS Glue packaging/scheduling remain unverified. No resources are provisioned.
