# Lifecycle and recovery

One Python service owns a SQLite database and a bounded worker pool. The database records desired work and progress. The [offline executor](local.md) uses local marker files. The [AWS driver](aws.md) stores Terraform state in S3. The [Alibaba Cloud driver](alibaba.md) uses OSS with TableStore locking.

## Ownership and concurrency

A slot belongs to `(event, platform, internal challenge ID, team ID)`. Each successful reservation gets a fresh random UUID called the generation. Use one database transaction to check for an existing slot, enforce the event quota and reserve the generation. A unique index on the slot for rows with no release time enforces exclusivity. Return the existing generation on repeat starts, even at capacity. Return a cleanup status while an old generation still owns the slot.

Persist the generation, owner, state and row version, stop intent, timestamps and deadlines, configuration snapshot, secret reference, worker claim, attempt counters and last sanitized error. The snapshot includes module digest, input values, profile revision, cloud account identity, region and exact backend address. Record state transitions and an audit entry atomically. Retain old profile revisions until all corresponding instances are gone.

Claim a job with a conditional update on the generation, state and version. Run external operations outside the transaction. Only the current worker may commit its result. Reject stale completions. A stop during creation records intent immediately and suppresses endpoint publication. Wait for the active operation to finish or be confirmed stopped before teardown. Never run apply and destroy concurrently.

## States

| Current state | Action | Next state on success |
| --- | --- | --- |
| `REQUESTED` | Finish the reserved generation’s recovery snapshot and resolve the secret reference | `APPLYING` |
| `APPLYING` | Apply the approved Terraform root in the generation’s work directory | `PROVISIONING` |
| `PROVISIONING` | Run any application setup and deliver the flag | `CHECKING` |
| `CHECKING` | Validate public outputs and run the target’s readiness check | `READY` |
| `READY` | Publish endpoints until stop or expiry | `STOPPING` |
| `STOPPING` | Withdraw endpoints, drain active work and run application cleanup | `DESTROYING` |
| `DESTROYING` | Destroy the pinned root, check leftovers and remove generation secrets | `DESTROYED` |
| `FAILED` | Keep the slot reserved, record the failed phase and schedule cleanup or operator review | `STOPPING` when safe |
| `DESTROYED` | Release the slot and retain audit metadata | Terminal |

A stop or startup timeout in any creation phase leads to `STOPPING`. A phase error after bounded retries leads to `FAILED`. Separate the cleanup retry budget from the creation budget. Preserve the last failure for operators after cleanup. Never release a failed generation solely because a timer elapsed.

Persist an intent marker before each external action. If cancellation precedes the first apply intent, skip Terraform teardown and remove any staged secrets. Once apply may have begun, check for partial resources even if Terraform never produced a state file. An expired worker claim alone does not prove the previous process has stopped.

## Time limits

- Record UTC deadlines in milliseconds. The startup deadline starts at reservation and includes queue time. A late readiness result cannot undo a timeout.
- The player lease starts at first readiness. Initial expiry is `ready_at + ttl_seconds × 1000`. The hard deadline is `ready_at + max_seconds × 1000`. Reconnecting never renews a lease.
- Allow renewal only when enabled and still ready with `now < expires_at`. Reset expiry to the earlier of `now + ttl` and the hard deadline. Check state, stop intent and expiry in the same transaction. Once expired, hide endpoints immediately and queue cleanup.
- Example with the [sample challenge](../examples/challenge.yaml) — ready at 12:00 UTC, initial expiry at 12:10. A renewal at 12:08 moves expiry to 12:18. Renewals at 12:16 and 12:24 move it to 12:26 and finally 12:30. A request at 12:30 cannot revive it.

## Provisioner contract

Each call receives the saved generation context. The offline test executor and Terraform executor share this interface. The platform never selects an executable or passes cloud arguments.

| Operation | Required behavior |
| --- | --- |
| `apply(context)` | Resolve the pinned bundle and identity, initialize the backend and converge resources. Return private output handles to the worker. |
| `setup(context)` | Converge application resources and secret delivery. Record references needed to undo partial work. |
| `check(context)` | Return pending, ready with validated public endpoints, or a sanitized failure. |
| `cleanup(context)` | Remove application resources for this generation only. Repeated calls tolerate previously removed resources. |
| `destroy(context)` | Use the saved bundle, inputs, identity and state location. Treat an unexpected missing state file as an investigation case. |
| `inspect(context)` | Report known resources, confirmed absence or unknown. Unknown blocks release. |

## Terraform state

Use the default Terraform workspace with an isolated working directory per generation. Store the state at a logical path such as `events/demo/rctf/hello/<generation>/terraform.tfstate`. Generate paths from validated internal names and the UUID. Resolve the exact backend fields once, including any prefix. Keep shared clusters, networking, identity foundations and backend storage in separate operator-owned roots.

| Profile | Backend settings |
| --- | --- |
| AWS | [S3](https://developer.hashicorp.com/terraform/language/backend/s3) with the full path as `key` and `use_lockfile = true` |
| Alibaba Cloud | [OSS](https://developer.hashicorp.com/terraform/language/backend/oss) with the parent path as `prefix`, `terraform.tfstate` as `key` and a configured TableStore endpoint and lock table |

Protect state as sensitive data. Use scoped worker credentials and encrypted, access-controlled storage. Refuse a mismatched account, missing bundle or unavailable lock. Never disable locking to recover a job.

## Recovery checks

| Offline scenario | Expected result |
| --- | --- |
| Two simultaneous starts, one free slot | One generation and one apply |
| Same team string across platforms or events | Distinct ownership and state paths |
| Unauthorized access to another team’s generation | No details returned and no state change |
| Crash during apply | Confirm the previous process is gone and inspect state before retrying. Escalate uncertainty. |
| Failed setup after partial creation | Drain, clean up and verify absence before releasing quota |
| Timer and renewal race | One conditional update wins. A renewed deadline invalidates the old timer. |
| Configuration changes during a lease | Teardown uses the original profile, bundle and backend |
| Repeated stop with the old generation or a stale worker callback after replacement | No mutation of the new generation. See the [rCTF limitation](platforms.md#compatibility-adapter) for requests without a generation. |
| Cleanup retries exhausted | Hold the slot and surface the generation and failed phase for operator action |
