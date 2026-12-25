# Amenity feature update (#124)

This local candidate chain connects a **new native amenity reference run** to the
existing strict-interior spatial rule, conservative SGIS fallback, cross-source
count suppression, complete-group same-source and additional duplicate rules,
110-store-type taxonomy, 17-type administrative-dong aggregation, and final
wide/quality tables. It invokes the original policy functions without changing
historical snapshot wrappers, their pinned hashes, or the accepted count policy.
No S3, RDS, Glue execution, collection, or service release.

Only invoke after `run_culture_source_update` has produced a new reviewed native
amenity master/duplicate candidate, or after a separately reviewed geography
change. Do not regenerate an unchanged candidate on the monthly schedule.
The eight source inputs may be mixed native runs; their reference handler
manifest and quality report are mandatory. The selected 427-dong region run
must have file, lineage, pytest and reproducibility PASS. Input artifacts and
SGIS fallback edition must be separately reviewed. The file names and hashes
are never inferred from `latest` directories.

## Exact private review contract

`--review` accepts a JSON object with `reviewer`, `review_ref`, and `files`.
Every file value is `{ "path": "<relative-to-data-root>", "sha256": "<actual-file-SHA256>", "bytes": <actual-file-size> }`.
The following are the exact roles, not names to invent or placeholders to use as
an approval. Build the JSON after checking the actual manifests and evidence.
Keep it in `data/storage` or outside the repo.

| Role | Actual input |
|---|---|
| master | `storage/processed/.staging/amenity_reference/runs/<run>/amenity_facility_master.parquet` |
| candidates | same run, `amenity_duplicate_candidate.parquet` |
| amenity_manifest | `validation/amenity_reference/handling/runs/<run>/manifest.json` |
| amenity_validation | same metadata run, `validation_report.json` |
| boundary | `storage/processed/.staging/region_master/runs/<run>/admin_region_boundary.parquet` |
| mapping | same run, `sgis_admin_mapping.parquet` |
| region_manifest | `validation/region_master/handling/runs/<run>/manifest.json` |
| region_validation | same metadata run, `validation_report.json` |
| sgis | actual reviewed SGIS Q2 2025 Seoul boundary ZIP (the existing fallback algorithm requires this edition) |

For incrementality, supply all four optional roles together. These are the exact
previous master, reviewed spatial assignment Parquet from subway coordinate sync
and its `subway_coordinate_sync_validation_report.json`, plus the associated
original SGIS crosscheck report (`prior_crosscheck_report`). The previous
assignment is reused only when the boundary, SGIS ZIP and crosswalk hashes are
unchanged and the relevant master fields, source version, ID and original
coordinates match. The previous sync report must bind the prior assignment and
primary boundary, the crosscheck report must bind all three geography artifacts.
The operator must verify that these historical reports belong to the same
reviewed spatial lineage; the sync report alone does not prove the old master
hash. If geography changed, omit all four roles after explicit review; fresh
assignment will be computed for all rows. No guessed corrections are applied.
New ambiguous or unresolved points remain unassigned, including source records
outside both boundaries; no nearest polygon assignment is forced. Existing
reviewed corrections are retained only for exactly matched unchanged records.

```powershell
python -m data.pipelines.run_amenity_feature_update --review $privateAmenityReview
# Only after input/edition review and changed-source handling:
python -m data.pipelines.run_amenity_feature_update --review $privateAmenityReview --execute-local
```

Default preflight is local hash/native report validation only. The execution
writes a fresh `data/storage/.runs/amenity_feature_update/<run>/` with all
spatial/duplicate/classification intermediate evidence, final wide table
`amenity_dong_features.parquet` (427 rows), and quality table
`amenity_dong_feature_quality.parquet` (427 x 17 = 7,259 rows). Count and NULL
semantics come from the existing policy. All Parquet outputs have readback
verification; aggregate counts are independently reconciled to classified
facility rows. The report is a pending-review candidate, not a native service
promotion receipt. Existing local candidates are never overwritten.

Known constraints: requires pandas, PyArrow, Shapely, PyProj and PyShp; it is not
included in the existing Glue worker bundle. Native taxonomy/source drift,
missing expected types, unexpected geography, and an empty duplicate candidate
set stop processing for review rather than silently changing policy. New manual
coordinate repairs and service approval remain separate. Fresh real-data runs,
previous lineage provenance, reproduction, actual resource capacity, cloud
reference packaging/publication and integration with regional assembly still
need validation. The focused unit tests cover input binding, reuse and decision
delegation. The additional native-chain synthetic test requires the full repo;
it is not a real-data integration test.
