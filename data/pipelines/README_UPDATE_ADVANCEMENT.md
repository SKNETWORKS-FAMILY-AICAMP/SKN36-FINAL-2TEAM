# Candidate checkpoint advancement (#124)

Python 3.12+. This adapter is local checkpoint bookkeeping after a real, verified
`publish_update_batch --store-candidates` run. It does not launch Glue, upload to
S3, collect data, load RDS or grant service eligibility.

- A raw observation is not a processed checkpoint.
- A prepared candidate is not a published candidate.
- Only a successful publication receipt tied to the exact plan, execution report,
  input fingerprint and output manifest can advance the individual task.
- Rebind the receipt to the actual remote manifest, raw approval and object checksums.
- Keep the original observation baseline unchanged; subsequent planning continues
  to surface affected unsupported downstream tasks. Failed tasks retain their old
  checkpoint. Successful tasks with unchanged input content are not reprocessed.
- Use the newly printed checkpoint file for future plans, keeping the original
  baseline file. Retain historical checkpoint files and publication reports.
- Run sequentially; concurrent checkpoint writers and distributed state are not
  implemented. Local reports are trusted operator artifacts. Do not hand-edit them.

## Usage after a real publication

```powershell
python -m data.pipelines.advance_update_checkpoints `
  --baseline $obs `
  --current $newObs `
  --checkpoints $cp `
  --plan $plan `
  --publication $publicationReport
```

`execution_report.json` must be next to the plan. The CLI never fabricates a receipt
for an unchanged batch; if no successful receipt exists, there is nothing to advance.
The current no-change case therefore needs no AWS invocation or advancement command.

## Regression tests

```powershell
python -m pytest data/tests/test_plan_update_batch.py data/tests/test_bind_update_checkpoints.py data/tests/test_run_update_batch.py data/tests/test_publish_update_batch.py data/tests/test_advance_update_checkpoints.py -q
```

Unit tests use synthetic receipts and mock remote validation. Actual changed-input
execution and remote publication/advancement still require end-to-end validation.
The original conservative observation algorithm detects new fingerprints; historical
content reversion, unsupported downstream adapters and distributed checkpoints are
not covered by this module. Do not enable periodic Glue scheduling yet.
