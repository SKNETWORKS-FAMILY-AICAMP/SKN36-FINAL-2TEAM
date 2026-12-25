# #124 RTMS read-only source binding / preprocessing preview

- Reuses `preprocess_seoul_rent.run`, including the original normalization, record-ID generation, duplicate-observation retention, amount conversion, quarantine and quality rules.
- Normal invocation compares two immutable raw observations without AWS calls. `--verify-source --end-month YYYYMM` explicitly reads live S3 manifest/checksum metadata even when unchanged; it does not download trade CSV bodies. `--execute-local --end-month YYYYMM` only executes if a selected partition's content changed and all 48 month/type slots are verified.
- The end month is explicit, not implicitly the current date. The window contains twelve completed months. Each selected source partition must have evidence for all 25 Seoul districts, including explicit zero counts. Pick the latest verified edition for each month/type, not the latest service-level manifest; equal timestamp with different partition content is blocked. No synthetic missing months or partial dataset substitution.
- Collectors' RTMS CSV header is identical to the legacy source header. Build a generated, combined Seoul-only CSV and an identity overlay with empty enrichment fields to preserve the original preprocessor contract. These are **generated compatibility inputs**, not original 수도권 files. The report binds each contiguous combined-row span to an exact S3 object SHA256 and source record index, including zero-row partitions. No new enrichment is fabricated. The input files remain next to the output for audit. These artifacts must not be passed off as the original source or as a reviewed enrichment. The existing legacy preprocessor uses the combined file digest, and `report.json` supplies the original per-source lineage.
- Outputs live only in `data/storage/.runs/rtms_source_replay/<run>`. The existing `storage/interim/price` and staging results are not overwritten. This preview is not a valid ready-for-handling receipt: reviewed enrichment, upstream handling bindings and independent approval remain required. No Glue invocation, S3 writes, RDS writes, or checkpoint advancement. Do not deploy this module as a production Glue worker yet.
- The `--execute-local` path uses the existing read-only download size cap (64 MiB/file), exact hashes and district-count reconciliation; a missing or oversized file fails closed. Metadata is reverified before final local publication. Keep the repository path short on Windows.
- Tests cover month/window selection, missing coverage, source metadata, CSV contract/counts, duplicate retention in the identity overlay, and failure paths with fixtures. The real-preprocessor test requires the repository's existing modules and pyarrow; the build environment may skip it. It uses synthetic CSV rows, not actual AWS data.

```powershell
python -m pytest data/tests/test_rtms_source_replay.py -q
python -m data.pipelines.run_rtms_source_replay --baseline $obs --current $obs
python -m data.pipelines.run_rtms_source_replay --baseline $obs --current $obs --verify-source --end-month 202611
```

Use an explicit reviewed changed observation for local replay; no collection is performed by this tool. Source verification does not certify upstream API completeness beyond the verified collection manifests.
