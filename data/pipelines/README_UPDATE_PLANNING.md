# #124 — Raw snapshot observation and impact planning

Python 3.12+ (tested with Python 3.13). This stage is read-only against AWS.
It reuses `audit_raw_backfill` and `run_local_backfill.storage_client`.

```powershell
python -m pytest data/tests/test_plan_update_batch.py -q
python -m data.pipelines.plan_update_batch
```

The first run records the currently observed immutable S3 Raw manifest history under
`data/storage/.runs/update_planning/<run_id>/raw_observation.json`. Save that path.
It is NOT a last-success or applied-data checkpoint: there is not yet complete
verified raw-to-processed lineage for every existing candidate.

To compare after collection has committed new raw manifests:

```powershell
python -m data.pipelines.plan_update_batch --baseline <previous-observation-path>
```

For an offline comparison, supply `--current <captured-observation-path>` as well.
Do not advance the observation baseline as if a successful processing batch had run.
A history removal, newly observable source without a baseline, missing data,
storage review, or checksum problem is reported as blocked, not unchanged.

Fingerprints are based on the sorted (filename, SHA256, bytes) set for each
verified raw run. An extra manifest with identical contents is not a change.
A different snapshot, including a historical backfill, is only an observed change;
operators/adapters must select the exact intended period and input snapshot before
execution. This stage does not choose the newest manifest automatically.

`update_dependencies.json` is a conservative proposed impact graph, not a
verified executable registry. The source group names ending in `_local` and other
unregistered names are placeholders for source adapters, not registered S3 sources.
The current scope excludes raw CCTV/bells and both lighting sources, and does not
include restricted GTFS. The graph includes the local safety aggregate dependency
without trying to upload it. Youth policy/loan products and other unintegrated
corpora need their own source bindings. The manifest audit verifies committed
S3 objects and live recorded storage references, not independent license validity.

The output is a topologically ordered impact plan. Multiple changes are grouped
into one proposed batch; zero affected tasks means zero proposed batches.
`execution_ready` is always false at this stage. Actual Glue invocations are zero.
Next: bind exact verified input/output snapshots, implement checkpointed
execution adapters, then wire a single Glue worker and scheduler. Production
RDS loading remains disabled until schema and service approvals are finalized.
