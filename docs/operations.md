# Event operator runbook

Use this guide with the [lifecycle](lifecycle.md) and the [deployment guides](../README.md#choose-a-deployment). The project is in development. Run a separately approved staging exercise before using it for a competition.

## Before provisioning

1. Assign an operator and a backup. Record the event ID, driver, account, region, shared resources, module revisions, expected team count, approved spending limit, stop time and owner of cleanup. Keep this inventory private.
2. Estimate simultaneous demand with `max_active` and reserve capacity for resources stuck in cleanup. At capacity, startup and held generations still consume slots. Count shared clusters, nodes, load balancers, storage, network traffic, logs and retained state versions separately. Configure budget alerts and service quotas. An instance cap cannot limit requests to public endpoints or guarantee a spending ceiling.
3. Choose an approved module and review its hooks and provider locks. Separate administrator access for shared resources from worker permissions. Confirm the exact account, backend bucket, lock configuration and, for Kubernetes, the `kube-system` UID. Preserve old catalog entries and worker profiles until their generations are gone.
4. Use an unprivileged Linux service account and one persistent private directory per event and driver. Set `umask 077` and use mode `0700`. Protect disk backups and the original workspaces, configuration, SQLite database, generation files and remote state versions. The runtime includes plaintext flags and private connection details.
5. Confirm UTC clock synchronization, private HTTPS routing and service credentials. Use separate tokens per event and platform. Disable proxy body logging, authentication header logging, caching, and automatic retries of mutations. Serve challenge workloads on a different domain from the platform.

## Launch and verify

Start with the [CTFd](ctfd.md) or [rCTF](rctf.md) instructions. The [launcher](../examples/server/app.py) uses these settings.

| Variable | Meaning |
| --- | --- |
| `INSTANCER_PLATFORMS` | `ctfd` by default, `rctf`, or `ctfd,rctf` |
| `INSTANCER_DRIVER` | `offline`, `aws` or `alibaba` |
| `INSTANCER_EVENT` | Operator event YAML path |
| `INSTANCER_CHALLENGES` | Colon-separated challenge YAML paths |
| `INSTANCER_RUNTIME` | Private persistent directory |
| `INSTANCER_CTFD_TOKEN` and `INSTANCER_RCTF_TOKEN` | Inject one secret for each enabled platform |

Use one Gunicorn worker process with the supplied [configuration](../examples/server/gunicorn.conf.py). It listens on `127.0.0.1:9080`. Keep the process running during cleanup. Opening an existing runtime can resume pending jobs immediately. Service shutdown pauses expiry processing and can leave cloud resources running.

From the repository root with the virtual environment activated and reviewed settings already injected, launch the service through a supervisor.

```sh
umask 077
gunicorn -c examples/server/gunicorn.conf.py --pythonpath examples/server 'app:build()'
```

Before opening the event, exercise two test teams. Verify duplicate starts resume the same generation, endpoints are distinct, flag scoring belongs to the correct team and one team can stop without affecting the other. Test expiry and renewal limits. For shared clusters, test egress restrictions, cross-team isolation and removal of the namespace and its Secret.

## Monitor active work

Run this on the worker host with the correct runtime selected. The [status script](../scripts/runtime_status.py) opens SQLite read-only and does not start workers.

```sh
python3 scripts/runtime_status.py "$INSTANCER_RUNTIME"
```

`reserved` counts all unreleased generations. `held` counts those blocked on operator review. The active list includes internal references, actions, deadlines and sanitized failures. Timestamps are UTC milliseconds. Keep the output private. Check for rising startup times, overdue leases, repeated failures, growing held counts, disk pressure and spend above the event plan. Investigate missing output or a database error separately from a zero count. Check the provider inventory as well as local state.

| Symptom | First checks |
| --- | --- |
| Starts rejected at capacity | Check reserved and held counts, service health and provider quotas. Review cost before increasing capacity. |
| Stuck in startup | Inspect the pending action, startup deadline, worker connectivity, module digest and readiness endpoint. |
| Account, backend or cluster mismatch | Restore the approved profile and original target. Stop mutations until identity and ownership agree. |
| Missing state or `errored.tfstate` | Preserve workspace and versions. Compare the original backend with provider inventory. Escalate missing ownership evidence. |
| Cleanup is held | Identify the generation and failed phase. Check for an existing process, active lock, surviving object or Kubernetes finalizer. |
| Verification outage | Check private API health and token mapping. CTFd uses the current generation. rCTF owns scoring independently. |

## Recover a held generation

1. Pause new starts and renewals at the private proxy. For CTFd block `POST /v1/ctfd/start` and `POST /v1/ctfd/renew`. For rCTF block `PUT` and `PATCH` on `/v1/instances/`. Keep status, stop and cleanup available while investigating. Never replay an old rCTF stop against a replacement.
2. Preserve the runtime, deployment version and audit trail. Verify that earlier Terraform and provider operations have ended. Compare the saved account, region, backend, module revision and resource ownership with the current environment. Never disable locks, clear a held row by hand or destroy shared infrastructure to free a slot.
3. Reconcile the cause using the applicable [AWS](aws.md#state-flag-delivery-and-recovery), [Alibaba](alibaba.md#private-downloads-and-recovery) or [Kubernetes](kubernetes.md#check-and-retire) instructions. If ownership is uncertain, leave the generation held and escalate to the responsible cloud administrator.
4. After reconciliation, use `service.retry_cleanup(generation)` in a trusted operator process. It queues inspection and cleanup. The shipped API has no public operator route. If using the command below, **first stop the normal supervisor and confirm the runtime lock is free**. Use the same service account, settings and reviewed revision. Set `GENERATION` to the confirmed held ID. Opening the launcher can also resume other pending work.

```sh
PYTHONPATH=examples/server python3 - <<'PY'
import os
from app import build

service = build().extensions["instancer"]
try:
    service.retry_cleanup(os.environ["GENERATION"])
finally:
    service.close()
PY
```

5. Restart the normal supervisor promptly so queued work continues. Repeat the status check. Confirm the generation disappears from the active list and its actual resources are absent. If the generation returns to a hold, preserve the evidence and investigate again before retrying.

## Drain and retire

- Block starts and renewals. Let current leases expire or let teams stop them. Keep workers, original credentials, backend storage and locks available through cleanup.
- Confirm `reserved` and `held` are both zero. Check the provider independently for functions, URLs, puzzle objects, namespaces, Secrets, ingress rules and any unexpectedly allocated resources. Empty local queues alone cannot establish cloud cleanup.
- Stop the service after the inventory agrees. Take a consistent protected backup with the service stopped and no surviving jobs. Include SQLite journal files and the full private runtime. Test restores in isolation with outbound cloud access disabled.
- Review shared infrastructure separately with its owner. Account for persistent clusters, nodes, load balancers, logs, TableStore and retained object versions. Follow the event retention policy for private data and audit records. Revoke temporary access after recovery and cleanup are complete.
- Record actual cost, tested versions, cleanup evidence and unresolved issues. Use the [release guide](releases.md#roll-back) for rollback and [security policy](../SECURITY.md) for sensitive incidents.
