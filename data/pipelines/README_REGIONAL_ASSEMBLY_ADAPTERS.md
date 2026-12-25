# #124 Regional assembly adapter

`admin_dong_features` and `regional_recommendation_candidates` are one local
assembly operation. They reuse #122's existing `assemble_regional_candidates.run`
and `publish_regional_candidates.snapshot_plan`; no publication function is called.

Read-only verification of the previously assembled snapshot:

```powershell
python -m data.pipelines.regional_assembly_adapters --assembly-run 20261224T095711_2287
```

This checks the assembly manifest, exact direct evidence hashes, nine table
references and actual Parquet metadata, not all ancestral raw inputs. It does not
update checkpoints or approval states. A missing or changed input blocks verification.

Manual local assembly of explicit reviewed runs (not a scheduled invocation):

```powershell
python -m data.pipelines.regional_assembly_adapters --assemble-local `
    --region-run <region-integration-run> --safety-run <safety-preview-run> `
    --housing-first-run <first-housing-preview> --housing-run <repeat-housing-preview> `
    --rent-run <verified-rent-run> --reviewed-by <operator> --review-ref <review-reference>
```

Replace the placeholders with actual reviewed runs. This invokes the existing
assembler exactly once. Its upstream checks may read local ancestral evidence;
no raw data or aggregates are uploaded. The reviewer arguments are an explicit
local execution gate, not an independent approval or storage license decision.
The inventory marks both nodes blocked when affected until fresh dependency
binding exists. Existing reviewed snapshots must never advance a fresh checkpoint.

Coverage: 2 direct pilot worker adapters, 11 native local adapters, 4 local
snapshot references, 2 S3 candidate references and 2 local assembly nodes.
All 21 nodes have an identified interface or reference; only 2 are connected to
the current monthly Glue worker. Eight nodes still lack fresh-handler/dependency
binding; the other 11 local adapters still need source/worker integration. No
scheduler, new AWS resource, Glue invocation, S3 write or RDS write is performed.
