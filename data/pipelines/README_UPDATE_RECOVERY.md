# #124 — Local batch recovery

Python 3.12+. The existing plan, execution report and publication interfaces are preserved.

- Resume uses the identical baseline/current observations, graph, checkpoint and saved plan. It never chooses a different input snapshot.
- Prepared tasks are reused only after local artifact validation. Failed or missing tasks may be explicitly retried once (at most two processing attempts per saved batch, counting an interrupted/missing initial result conservatively). Each retry reserves its budget in the atomic execution report before processing. The previous result and partial workspace remain available; a failed workspace is moved to `failed_attempts/<task>/initial_attempt`.
- A retry reruns the failed **dataset preparation**, not individual internal subprocess stages. No implicit retries, source collection, S3 writes, Glue or DB operations occur. Remote source/candidate checks still run before processing. Publication can be retried separately using the previous immutable publication interface.
- Local initial preparation, recovery and publication CLIs serialize on `.batch_mutation.lock` inside the batch folder. If the process is killed abruptly, the lock may remain. Confirm that no process is running and inspect `execution_report.json` and `publication_attempts/` before manually removing an empty lock directory. Do not clear retry history. This is a local guard, not a distributed lock across hosts or different batch IDs.
- Resume is forbidden once `publication_attempts/` exists so published receipt hashes cannot be invalidated by mutating the execution report. Retry preparation first, then publish. If publication already started, finish/retry publication and advance verified successful task checkpoints before planning remaining work separately. An exhausted retry requires manual review and a new batch plan, not deletion of the attempt count.
- A dry run does not connect to AWS. A no-change plan does not require an execution report and returns without executing processors. If the initial AWS connection failed before creating an execution report, create a new batch from the unchanged input observations; no processing has occurred in that initial attempt.

```powershell
python -m data.pipelines.resume_update_batch --baseline $obs --current $current --checkpoints $cp --plan $plan
# Only after reviewing RETRY_READY, for a batch with actual failed preparation:
python -m data.pipelines.resume_update_batch --baseline $obs --current $current --checkpoints $cp --plan $plan --execute-local
```

The new local recovery tests use mock adapters and local temporary files. Live changed-input execution, per-stage resume, distributed coordination and AWS Glue deployment are not yet validated. RDS remains out of scope until schema design is complete.
