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
