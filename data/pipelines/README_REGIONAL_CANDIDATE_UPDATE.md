# #124 — reviewed incremental regional composition

Python 3.12+; Python 3.11 syntax compatible. Uses existing pandas, PyArrow,
`publish_regional_candidates` and native handler reports. No new AWS resources.

The existing `assemble_regional_candidates` produces a nine-table candidate
set from the exact geography, housing repeat, rent audit and existing safety
and regional snapshots. This module uses that set as a base, and replaces only
explicitly reviewed amenity wide/quality outputs and district crime outputs.
The new transit adapter revalidates *unchanged official* counts; national
candidate mappings never change the service count. This is a local composition
adapter, not a new official geography builder or a live worker.

## Read-only base verification

```powershell
python -m data.pipelines.run_regional_candidate_update --base-assembly 20261224T141518_8600 --reviewed-by "안효원" --review-ref "기존 후보 산출물 검증"
```

No override produces `NO_REGIONAL_REPLACEMENTS`. All nine referenced Parquet
files, metadata, PKs, and base 427-dong domain are verified. The wide table must
have the existing 39-column schema including the 17 named amenity counts and
the two official transit count fields; schema differences block instead of
renaming/guessing columns. This mode does not generate a new candidate.

## Explicit local replacement

Supply `--amenity-run`, `--transit-run`, and/or `--crime-run` with actual output
run IDs from the respective adapters, plus the base assembly run and actual
reviewer/reference. The default mode validates only and prints the changed and
unchanged table sets. If table contents change, it saves a binding JSON and its
canonical SHA256. Execute only the exact reviewed binding:

```powershell
python -m data.pipelines.run_regional_candidate_update --binding <binding.json> --binding-sha256 <digest> --execute-local
```

The operator is responsible for ensuring the selected reports are current.
The composer cannot establish fresh S3-source binding for the entire dataset.
Inputs and outputs are pinned by SHA256 and bytes; new amenity wide and quality
counts are independently reconciled and NULLs retained. Current geometry must
be the exact base master/boundary evidence (not just identical ID sets).
Changed geography requires a new coherent upstream assembly, including safety
and official transit reviews; changed housing/rent also requires a new base
assembly with existing native audit/reproducibility gates. The existing 39-column
contract is retained. Crime remains a district reference, not a dong score.

If a new assembly is actually generated, it is compatible with the existing
`publish_regional_candidates` manifest contract. First use its dry-run with
`--assembly-run <new run> --previous-storage-report <previous report>`; actual
S3 candidate publication still requires explicit storage permission attestation.
Only changed bytes are newly published; unchanged tables retain their original
manifest/lineage. This adapter never invokes Glue, writes to S3/RDS, advances a
checkpoint or approves service data. GTFS, raw CCTV/bells and both lighting
datasets are excluded. The existing nullable derived safety aggregates are
retained only in the reviewed base; no new safety aggregation is performed.

## Verification limitations

Dataframe unit tests cover keyed replacement, null policy, count reconciliation,
version mismatches, excluded paths/columns, and official transit count invariants.
Actual Parquet schema compatibility and full native-run integration require the
project data and PyArrow runtime. No real candidate, publication or AWS execution
has been performed by these tests. `incremental_composition` in the new manifest
records the base assembly and exact override review separately; `source_runs`
continues to describe the base, not a new full upstream run.
