# Verified file-source preprocessing (#124)

Local replay for four existing approved file-download sources: `bus_stops`,
`crime_stats`, `stores_package`, `medical_package` (hospital and pharmacy
CSV members). Reuses the D06/D07/D08 source preprocessing engine. No collector,
Glue submission, S3 write, candidate promotion or checkpoint advance.

Apply `file_source_engine.patch` once. The engine keeps its original default
behavior; this adapter supplies a reviewed source period/encoding and the exact
25 Seoul district columns for the crime file. The original file/ZIP is checked
against the S3 manifest; only the uniquely selected CSV members are copied.
ZIP traversal, ambiguous members and oversized files are rejected. The original
archive path/member/hash are retained in the adapter receipt. An initial missing
baseline is not treated as an applied checkpoint. The crime year still needs
source verification; no dong-level crime score is generated. Existing facility
quality and regional mapping reviews remain mandatory.

## Offline plan (PowerShell)

```powershell
python -m data.pipelines.run_file_source_update --baseline $obs --current $current
```

Unchanged files are skipped. Missing/restricted/history-invalid sources remain
blocked. To process a changed or first verified source, review its actual S3
manifest and the applicable provider edition and save a private JSON outside
Git. Each selected source has exactly the following fields (example shape only):

```json
{
  "medical_package": {
    "raw_manifest_key": "<exact verified raw manifest key>",
    "raw_sha256": "<actual ZIP SHA256>",
    "reference_period": "<reviewed YYYY-MM>",
    "reviewed_by": "<actual reviewer>",
    "review_ref": "<actual evidence>",
    "allow_initial": true
  }
}
```

Stores/medical use YYYY-MM; district crime uses YYYY-MM-DD; bus stops uses null
because the original row reference dates are retained. Do not infer a data
edition from an upload date. `allow_initial` is an explicit review for a new
source only. The manifest must be a verified native `file_download` snapshot,
not an older unbound local archive. Do not process unchanged data solely to
smoke-test this adapter. For the next genuinely changed window:

```powershell
python -m data.pipelines.run_file_source_update --baseline $obs --current $current --reviews $privateReviewJson
```

Outputs are the existing preprocessing run paths under `data/storage/interim/`
and `data/storage/rejected/`, with an adapter report at
`data/storage/.runs/file_source_update/<run>/report.json`. Medical and store
outputs use the existing D07 contract and can be selected by the mixed-input
amenity loader; a combined health/store/culture handler execution is not yet
orchestrated by this module. Downstream mapping, facility dedup review, annual
crime reference construction, cloud execution and publication remain pending.
No permissions or infrastructure changes. Excluded lighting, CCTV/bell and
GTFS inputs are not selected by this adapter.

The unit tests exercise source selection, archive safety, hash checks, district
headers and simulated replay calls. The native preprocessing engine and new
provider editions have not been run against live data as part of these tests.

## District crime reference handling

For a changed/initial `crime_stats` source, add `--safety-reference-run <existing
reviewed safety run ID>` to the existing `--reviews` execution. The exact review
must cover the source edition, geography compatibility and data rights. The
adapter verifies the existing safety snapshot's hashes, uses its pinned region
master and previous district table schema, and regenerates only the district
crime candidate. Compact and spaced Seoul district labels are mapped to the
25 exact district names. Unknown counts stay NULL; major/minor categories are
not summed, and neither a dong assignment nor a safety score is created.
A schema change, incomplete coverage or changed region-master dependency blocks
execution. The candidate is stored locally at
`storage/.runs/crime_district_update/<run>/`, with source and reference evidence.
No S3 publication, checkpoint advancement, service promotion or Glue execution.
The other three safety references are not refreshed. Restricted light datasets
and raw CCTV/bell/GTFS data are not opened by this adapter. The real Parquet
schema and native runtime must still be checked with a legitimately changed
source; pure mapping and mocked execution tests do not establish that result.
