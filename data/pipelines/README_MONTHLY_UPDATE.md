# Monthly update coordinator (#124)

One CLI for the existing two-source monthly pilot; **not** the entire 40-source
pipeline. Default is a local/offline plan. It lists all 21 tasks, unresolved
sources and 38 manual-review sources. The date window follows update_schedule.json.
No collectors or Glue jobs are launched in dry-run, and no cloud writes occur.

```powershell
python -m data.pipelines.run_monthly_update --baseline $obs --current $current --checkpoints $cp
```

The explicit `--execute-pilot --deployment <reviewed-contract.json>` path is for
a future deployed and independently reviewed job. The deployment contract uses
exactly the fields required by `validate_deployment` in run_monthly_glue_batch.py.
It is not generated from get_job output. Before any claim, verify trusted artifact
locations/content, IAM, private networking, Glue 5.0 offline wheels, and actual
bucket owner/permissions. The coordinator checks job settings, bucket identity,
SDK retry settings, live raw state and monthly eligibility. It calls existing
collection and dispatch functions; changed inputs share one Glue invocation,
no changed inputs cause none, and collection failure stops dispatch. It does not
create a job, deploy a scheduler, consume service requests, or write RDS.

`--adopt-month YYYY-MM` is read-only AWS verification. It requires the original
baseline/checkpoints for that claim and verifies the worker's exact result and
remote publication evidence using the existing advancement routine. It saves new
local candidate checkpoints only if the verification succeeds. Pending downstream
work and the global baseline remain intact. Do not substitute these candidate
checkpoints for independently approved service state. There is no automatic
resubmission or catch-up after a claim, ambiguous network outcome, or failure.

Outputs: `data/storage/.runs/monthly_update/<run>/`. Keep the pre/post collection
observations, dispatch and worker receipts for operator recovery. Full data source
coverage, cloud reference provisioning, RTMS Glue runtime integration and actual
AWS deployment are still prerequisites for full automation. Do not run the pilot
as a substitute for these tasks.

## Reviewed collection of the remaining approved sources

The same coordinator can plan a group of 17 non-pilot collector adapters. The
other 21 graph sources remain manual-only; the two direct pilot sources retain
 their original workflow. Each source still needs an allowed registry policy and
 an approval reference. Missing raw snapshots can be collected for initial review,
 but are not silently treated as an applied baseline. Already observed monthly
 snapshots are skipped conservatively. Large file downloads require explicit
 `--allow-large`. The dry-run does not create an AWS client.

```powershell
python -m data.pipelines.run_monthly_update --baseline $obs --current $current --checkpoints $cp --review-sources
```

After an actual monthly review, use `--collect-reviewed --reviewed-by <name>
--review-ref <evidence>` instead of `--review-sources`. Optionally repeat `--source`
to select a group; omitting it selects all 17 supported sources, subject to the
same live preflight. The configured monthly window is enforced. One immutable
review collection claim and result per month in the existing processed bucket
prevent automatic duplicate runs; this is distinct from the original pilot claim.
A partial failure or ambiguous write requires manual review, not a retry. Before
use, review IAM conditional-write access to these two additional control keys.
The batch executes the existing collectors serially and checks the exact new
raw manifests and content fingerprints. It does not run ETL, start Glue, advance
checkpoints, or approve service data. Sources skipped or blocked remain visible.
The new collection path is unit-tested with simulated receipts, not deployed or
verified with live provider calls. The cloud handling and scheduler remain open.

## Reviewed combined dispatch (RTMS profile)

The previously collected, exact reviewed observation can now dispatch the two
existing direct candidates and the RTMS compute/publication chain in a **single**
Glue runtime. This route is separate from the pilot collector/dispatcher but
shares the same immutable `glue_claim.json` slot per KST month. An ambiguous or
failed submission consumes the slot. No child Glue jobs are started. No ready
direct task and no new selected RTMS content means zero Glue starts; a changed
raw manifest alone is not sufficient to rerun RTMS. Other downstream tasks remain
pending (including the regional assembly and independent approval of RTMS).

Do not deploy or start this profile until actual job capacity/timeout, IAM,
artifact hashes, immutable inputs, current reference editions, independent storage
review and retention policy are verified. The current dispatch gate still requires
Glue 5.0, G.1X x2 and a 10-minute timeout; the native workload has not been proven
to fit this envelope. The Docker import check is not a managed Glue workload test.
The job contract requires `--profile rtms` as a non-overridable argument in
addition to the existing fixed arguments. The same job name and shared claim
prevent simultaneous pilot and RTMS starts. A pilot-only deployment cannot
accept the reviewed combined claim. Neither profile is automatically deployed.

The coordinator's explicit `--dispatch-reviewed --deployment <reviewed deployment
contract> --batch-review <review.json>` path accepts already collected inputs,
not an instruction to collect. Use `--baseline`, `--current`, `--checkpoints`
as before. Complete the standalone approved collectors first, capture one
verified current observation and independently review it. This is an operator
workflow, not a deployed scheduled collector. `--current` must be the exact
observation referenced by `observation_sha256`; the coordinator independently
compares it to live raw metadata before dispatch. The review contract is:

```json
{
  "observation_sha256": "<planner.digest of exact current observation>",
  "reviewer": "<actual reviewer>",
  "review_ref": "<actual input and reference edition review evidence>",
  "rtms": {
    "end_month": "<previous completed YYYYMM at the scheduled KST window>",
    "reference_sha256": "<approved reference manifest digest>",
    "prior": {
      "replay": {
        "status": "SOURCE_BOUND_PREPROCESS_PREVIEW",
        "service_eligible": false,
        "fresh_source_binding_verified": true,
        "source_selection": "<exact source_selection object from reviewed prior replay receipt>"
      }
    },
    "storage_review_ref": "<actual derived aggregate private S3 rights review>"
  }
}
```

`source_selection` is an object copied from an actual verified receipt, not a
string or fabricated example. `rtms: null` explicitly excludes the RTMS chain.
After the first cloud candidate, `prior` can instead be
`{"candidate_key": "<verified immutable candidate key>", "candidate_sha256": "<canonical manifest digest>"}`.
A review must explicitly cover the applicable reference dates and detached road
coverage; fixed October 2026 references cannot be assumed valid for later windows.

`--adopt-month YYYY-MM` verifies the common worker receipts, rebinds direct
checkpoints and verifies the RTMS candidate manifest and exact source selection
against the claim. It returns a local `rtms_candidate_pin` for the next reviewed
comparison, not a native/global checkpoint or a service release. The RTMS
candidate stores aggregate and bounded metadata only; row-level lineage and
intermediate files are not retained by the disposable Glue runtime. Missing
receipts, partial success or timeout require operator investigation, not a second
job submission. There is no automatic promotion, RDS write or scheduler.

Remaining work: other source-specific native handlers and reference provisioning,
regional assembly, operational scheduler, monitoring, full lineage retention,
actual managed Glue execution and independent approval. The combined route is
not full DAG automation.

## Additional reviewed rental-law candidate (remaining ETL)

The optional `law` review field connects the existing source-bound rental-law
replay and immutable candidate publication to the same monthly claim and same
Glue runtime. The law pipeline verifies the complete 16-edition native collection
manifest, downloads the pinned bytes, runs the existing law preprocessing and
handling code, checks source/record lineage, and retains the two JSONL candidate
files and source evidence in private S3. It does not rebuild the legal RAG corpus,
update statutory formulas, approve service data, or advance the global baseline.

Review form: `law: {"prior": null, "storage_review_ref": "actual source and derivative storage evidence"}`
for the first changed source; later use `prior: {"candidate_key": "...", "candidate_sha256": "..."}`
from the verified adoption report. An exact matching source fingerprint skips law
compute. With no other ready work this means zero Glue starts. This is byte-level
change detection, not legal semantic-equivalence detection. The previous historical
law snapshot is not retroactively bound to a fresh native source.

**Deployment compatibility:** this code requires a new reviewed source bundle.
The existing job remains usable for the existing direct/RTMS contract only. A law
claim verifies the deployed bundle hash and actual required source members before
taking the monthly slot; an old bundle is rejected. Update the existing job and
repin the coordinator state only after the final combined worker is reviewed.
Do not build from a dirty working tree, particularly local edits to
`preprocess_rental_laws.py`. No deployment changes are part of this patch.
