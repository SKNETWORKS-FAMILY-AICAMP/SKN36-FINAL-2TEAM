# #124 Finance rule source-bound local replay

Python 3.11+ syntax, native environment dependencies already used by the project.
This is a local candidate adapter, not a deployed Glue task or legal approval.

## Offline plan (no network)

```powershell
python -m data.pipelines.run_finance_rule_update --baseline $obs --current $current
```

Only changed source/dependency tasks are proposed. A blocked source never becomes a
successful update. The brokerage table registry is currently storage-review-required;
changes to a local-only table alone are not detected by the cloud observation DAG.

## Reviewed execution

Run only for a task reported `REVIEW_REQUIRED`. Construct a private review JSON
outside Git, based on the actual selected manifest and its verified SHA-256. The
keys of this JSON are task names; omit tasks you do not authorize.

- `brokerage_fee_rules`: `reviewed_by`, `review_ref`, `raw_manifest_key`,
  `raw_sha256`, `table_sha256`. Table must be the reviewed local
  `data/storage/raw/legal/brokerage_tables.json`. No upload is allowed by this
  adapter. A storage rights decision is required before cloud migration.
- `legal_conversion_rules`: `reviewed_by`, `review_ref`, `raw_manifest_key`,
  `raw_sha256`, `rate_candidate_key`, `rate_candidate_sha256`. The candidate
  digest is the canonical document digest used by `bind_update_checkpoints`,
  not an S3 ETag. It must bind the latest verified BOK raw content. The
  direct collector returns two articles rather than the legacy full-law format;
  the adapter preserves missing MST and source URL as null. The original
  `handle_rent_conversion.build_rule` edition and text checks still apply.
  New legal editions/formulas require policy review. The computed rate is for
  the original fixed policy reference date (2026-12-18), not current or historic
  legal validity certification.

```powershell
python -m data.pipelines.run_finance_rule_update --baseline $obs --current $current --reviews <private-review-json>
```

The source manifest must be a verified native `collect` snapshot. Legacy backfill
is not accepted as fresh source evidence. Unchanged legal input may be selected
when the base rate dependency changes, but a native collection snapshot is still
required. Live raw observation, source SHA/size, exact law/ordinance coverage,
local reviewed reference, candidate source binding, native output, and recheck
are required. Output remains under `data/storage/.runs/finance_rule_update`.

No collectors, S3 PUT, Glue invocations, database loads, independent service
approval, RAG updates, or checkpoint advancement. Reproducibility is NOT_RUN.
Mock/pure tests cover the plans, source manifest, collector JSON, review pins,
and latest-rate binding; native Parquet/replay with real inputs must be verified
separately. Do not interpret a candidate as legal advice or a service release.
