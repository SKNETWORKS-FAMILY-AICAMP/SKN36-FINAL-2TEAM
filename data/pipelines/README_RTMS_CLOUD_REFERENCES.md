# RTMS compute references (#124)

Build a narrow reference inventory from the existing verified rental handling
manifests and the pinned enrichment inputs. Include building annex evidence,
region/building/boundary inputs, road export and navigation road evidence.
Exclude the old rental interim, ledger and price samples: those are generated
by each new rental replay. No collectors or handlers run. No raw lighting,
CCTV/bells, GTFS, secrets, code, or arbitrary directory archives are allowed.

```powershell
python -m data.pipelines.rtms_cloud_references --reference data/configs/rtms_local_chain_reference.json
```

Review every file listed in the inventory for source and derivative private
cloud storage rights. In particular, the building registry references, road
export, administrative code history and annex ZIP need explicit review. The
inventory verifies local content, not storage permission. The prior candidate
storage attestation does not authorize these reference files.

Only after real review of the exact inventory, use the same command with
`--store --approved-sha256 <inventory SHA256> --reviewed-by <name> --review-ref
<actual evidence reference>`. The private/encrypted processed bucket is checked
by the existing storage client. Content-addressed objects and the final manifest
use conditional writes under `processed/references/rtms/`; the manifest is
published last. IAM may not yet permit that prefix. Do not broaden IAM without
review. There is no automatic policy change or paid compute start. Existing
objects are reused after remote size/checksum verification.

The `restore` library function accepts the trusted manifest document and its
expected SHA256 and restores only the verified files into a fresh workspace.
It rejects overwrites, symlinks, unexpected paths and checksum mismatches. After
a failed restore, discard the isolated workspace rather than continuing with
partial inputs. Use a separately reviewed pinned code bundle. This is compute
reference provisioning only, **not** the full regional assembly reference set,
Glue runtime integration, a scheduler, a new RTMS checkpoint or service approval.
The current local chain still expects historic rental and assembly artifacts;
cloud execution needs an independent fresh-workspace entrypoint. No deployment
or production AWS validation has been performed by the unit tests.
