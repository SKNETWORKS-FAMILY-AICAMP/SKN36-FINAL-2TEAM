# #124 — Changed national bus-stop reference processing

This adapter connects the changed `bus_stops` file replay to the existing
`data.handling.transport.handle_bus_network.build_bus` implementation, without
recomputing rail, fares or unrelated data. The national stop dataset is not
an authoritative Seoul NODE_ID inventory. All resulting crosswalks remain
candidates; no routing or final dong facility counts are activated.

## Offline plan (no AWS, no processor)

Use the exact baseline/current observations that produced the file report:

```powershell
python -m data.pipelines.run_bus_reference_update `
  --baseline $obs --current $current --file-report $fileReport
```

`$fileReport` is the actual path to the `run_file_source_update` report.json.
An unchanged source returns `BUS REFERENCE: UNCHANGED | PROCESSORS: 0`.
A changed source needs a successful, complete, explicitly reviewed file replay
first. A blocked source, stale report, changed route source, or missing output
stops rather than silently falling back.

## Reviewed changed-source handling (local candidate only)

Review the actual route edition (including source rights, date compatibility,
Seoul scope and quality). Use the preprocessed bus_routes manifest from its
existing full run, not an unrelated file or the newest arbitrary run. Example:

```powershell
$routeRun = Read-Host 'Verified route preprocessing run ID'
$routeManifest = "data/storage/interim/transport/d06_d07_d08/runs/$routeRun/bus_routes/manifest.json"
$routeSha = (Get-FileHash -Algorithm SHA256 -LiteralPath $routeManifest).Hash.ToLowerInvariant()
$reviewer = Read-Host 'Actual reviewer'
$reviewRef = Read-Host 'Actual route edition and rights review evidence'
python -m data.pipelines.run_bus_reference_update `
  --baseline $obs --current $current --file-report $fileReport `
  --route-run $routeRun --route-manifest-sha256 $routeSha `
  --reviewed-by $reviewer --review-ref $reviewRef --execute-local
```

The input edition is an operator-reviewed local reference, not an independently
verified new raw route snapshot. The national stop source is reverified against
live S3 before and after handling. Native input sidecars, hashes, schema, source
row counts, natural keys and Seoul stop scope are checked. The existing native
builder is reused; the adapter separately verifies output row counts, foreign
keys, candidate coverage, lineage and Parquet readback. The output is stored in
`data/storage/.runs/bus_reference_update/<run>/` with five bus tables, lineage,
and report.json. No AWS writes or database writes. No checkpoint is advanced.
The process does not read GTFS or excluded lighting datasets.

## Remaining work / limitations

Actual native execution on a newly observed file and Parquet schema compatibility
must be verified on the full repository. A changed route edition requires its own
source-bound replay. An approved official stop master and subsequent coordinate,
identity and spatial inventory review are required before updating final bus
facility counts. National candidate crosswalks alone are not sufficient. The
legacy final inventory, rail reference and current service data remain unchanged.
This module is local-only; not bundled into the currently deployed Glue worker.
