# Source-bound cultural facilities update (#124)

This is the local bridge from the five approved cultural API source snapshots to
existing D07 preprocessing and `amenity_reference` handling. It does not start
Glue, collect APIs, write S3/RDS or release service data. It is not yet wired to
the cloud worker. Existing preprocessing and handling rules remain in place.

Apply the supplied `amenity_mixed_inputs.patch` to the existing native handler.
`input_contract.load_inputs` still accepts its original single-run signature.
It now also accepts exactly eight explicit source-run IDs, checking each source
against its own original manifest/schema/validation and optional run summary.
No copying or rewriting old sidecars to make a synthetic common run.

```powershell
python -m data.pipelines.run_culture_source_update --baseline $obs --current $current
```

The default is an offline plan. Unchanged content invokes zero processors. Only
newly observed latest culture fingerprints are selected. A changed or newly
observed non-culture dependency blocks this partial update. For a future changed
window, the reviewed local execution requires an actual existing full D07 run
(`stores`, `hospitals`, `pharmacies`, five culture datasets) and a real review of
its suitability. Use the actual run ID, not a guessed value:

```powershell
python -m data.pipelines.run_culture_source_update --baseline $obs --current $current --execute-local --previous-preprocess-run <reviewed D07 run ID> --reviewed-by <reviewer> --review-ref <actual evidence>
```

The unchanged culture sources must match the exact currently observed raw file
hash. Fresh culture sources must contain a native complete API collection
manifest. Downloaded file hashes and row counts are verified; the existing D07
engine processes only changed sources. The existing reference handler consumes
all eight source-specific runs and runs its native tests. The three non-culture
sources remain explicitly pinned local inputs, not freshly verified against new
raw sources. The resulting reference master and duplicate candidates remain
pending review; no region assignment or facility deduplication approval is
implied. Reproducibility is pending. The existing D07 engine may still report
legacy completeness warnings even though the fresh source has a separately
verified collection receipt. Preserve both, rather than fabricating an old
collection summary. Keep output and source evidence in the ignored storage tree.

The current native duplicate review scripts and boundary aggregation have
hard-coded historical input hashes. Do not bypass those checks: parameterize
and review their new inputs before connecting final admin-dong features or Glue.
A full fresh D07/Glue E2E execution was not performed by the fixture tests.
