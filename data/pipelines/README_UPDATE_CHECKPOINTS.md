# #124 — Candidate checkpoint initialization

Python 3.12+. This is a read-only AWS initialization, not an ETL job or service release.

Use the exact observation from `plan_update_batch`:

```powershell
python -m pytest data/tests/test_bind_update_checkpoints.py -q
python -m data.pipelines.bind_update_checkpoints --observation data/storage/.runs/update_planning/20261224T101654_f744/raw_observation.json
```

The adapter reads pinned candidate manifests from the existing candidate index,
checks their remote SHA-256 references, validates the exact raw manifest and
file references, compares recorded storage approvals to the live registry, and
binds the raw fingerprint present in the prior observation. Only `base_rate_history`
and `public_rental_notices` have supported direct raw source bindings in this
implementation. The report is a local immutable initialization for those existing
processed candidates, not a claim that other observed snapshots were processed.
Other tasks remain unbound. No newest-run guessing, no collection, no S3 writes,
no Glue jobs and no RDS writes. Existing S3 manifest integrity checks are reused.
The hashes of decoded manifest documents are canonical JSON digests, not byte-level
S3 object checksums (the existing read_manifest verifies those separately).

This does not independently establish source licensing, current policy validity,
full ancestral lineage, code-version equivalence, or service approval. Do not
set an applied-service pointer from this file. Future adapters must bind precise
upstream artifacts and code/config versions; changes need a successful verified
candidate publication before the candidate checkpoint advances. The historical
legal conversion pilot also reads full `rental_laws.json` and pins a reference
date, so it cannot yet be treated as an automatically refreshable adapter.
