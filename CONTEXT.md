# cloud-instancer

**Project scope.** This document records what the three reference projects share and the plan for the first release. See [project progress](PROGRESS.md) for completed steps and verification. Live validation is pending.

## Goal

Give CTF organizers one service for starting, checking and removing temporary challenge environments. A team should be able to request an instance from its competition platform, reconnect to the same instance while it is active, and stop it early. The service should clean up expired instances and tell operators when cleanup needs attention.

An organizer chooses a platform integration and a cloud profile independently. The first release targets all four combinations below. A challenge author supplies a Terraform module for each cloud the challenge supports. Changing platforms should leave that module untouched.

| Platform | AWS | Alibaba Cloud |
| --- | --- | --- |
| CTFd | Reference in The Ever Given | Reference in Neverland’s Cave |
| rCTF | New integration to validate | New integration to validate |

## What the reference projects establish

| Project | Platform integration | Provisioning | What to carry forward |
| --- | --- | --- | --- |
| The Ever Given | CTFd flag plugin and player portal | Per-team AWS Terraform with S3 state, followed by Gitea and runner setup | Separate infrastructure creation from application setup and readiness |
| Neverland’s Cave | CTFd flag plugin and player portal | Per-team Alibaba Cloud Terraform plus Kubernetes workloads on a shared ACK cluster. Team state defaults to local storage with an OSS option | Give shared resources and team resources separate lifetimes |
| FireSale | Kona configuration for rCTF and a quiz that accepts `RCTF_FLAG`. A separate deployment has CTFd support | Docker services. AWS can host the deployment | Treat the platform’s flag and connection settings as integration details |

The two CTFd plugins delegate flag checks to the instancer. The player portal handles instance requests. FireSale’s `github/kona.yaml` names a Docker instancer and describes its service, timeout and exposure settings. A separate review of OtterSec rCTF v2.1.6 identified the [provider protocol](docs/platforms.md#rctf). The adapter targets this version. The version running at any particular event still needs verification.

### Shared logic

All three Python implementations have identical `instancer/states.py` files. The Ever Given and Neverland’s Cave also have identical `orchestrator.py` and `store.py` files. FireSale follows the same design.

1. Resolve a team identity and check ownership of each request.
2. Use SQLite to enforce one active instance per team and challenge and record an audit trail.
3. Let background workers claim work, run provisioning steps and retry failures.
4. Return connection details when the instance is ready.
5. Reconcile expired instances and stalled work. Run teardown and check for leftover resources.

The existing creation sequence is `REQUESTED → APPLYING → PROVISIONING → RUNNER_STARTING → READY`. Normal teardown is `STOPPING → DESTROYING → DESTROYED`. A failed instance can enter cleanup from `FAILED`. The name `RUNNER_STARTING` comes from The Ever Given. A general readiness check would work for a runner, a web service or a Terraform-only challenge.

## Proposed design

Keep a single Python service and SQLite database for the first deployment. Run one service replica with bounded worker concurrency. This preserves the existing worker model and gives organizers a small installation to operate.

| Component | Responsibility |
| --- | --- |
| Platform adapters | Authenticate requests, resolve a stable team identity, translate lifecycle requests and handle platform-specific flag verification |
| Lifecycle service | Enforce ownership, deduplicate requests, apply quotas and time limits, persist progress, retry cleanup and record audit events |
| Terraform executor | Run approved modules in isolated working directories, read declared outputs and destroy resources using the original module version and state |
| Cloud profiles | Supply AWS or Alibaba Cloud provider settings, credentials by reference, region and state backend configuration |
| Challenge definition | Select a module and cloud profile, declare inputs, player-visible outputs, lifetime and optional setup, readiness and cleanup steps |

For example, a CTFd team requests a web challenge on AWS. The adapter resolves the team, the service reserves its instance and a worker applies the configured module. After a readiness check, the team receives its URL and expiry time. An rCTF deployment of the same challenge uses the same module and worker. An Alibaba Cloud deployment selects its own module and cloud profile.

### Operational requirements

- Scope ownership to event, platform, challenge and team. Give each new instance a unique generation ID so delayed cleanup cannot delete a replacement.
- Keep shared infrastructure in separate Terraform roots. Team teardown must never destroy an event’s cluster, network or state storage.
- Persist the state location and module revision before applying. Serialize operations per instance and retain recovery information after failed creation or destruction. Surface unresolved cleanup to operators.
- Accept only operator-approved modules and inputs. Keep credentials, flags, state files, plans and raw Terraform logs out of Git and player responses. Return only explicitly declared connection fields.
- Provide a test executor and harmless examples. Keep source challenge content, event configuration and deployment archives outside the reusable repository.

## How we would verify the first release

Start with offline tests for duplicate requests, cross-team access, timeouts, restart recovery, partial creation and repeated teardown. Run a small example against each platform/cloud pairing before marking it supported. Record the tested versions and verify that team resources disappear while shared resources remain. Live cloud tests require a separately approved environment and budget.

Documentation should include a local quickstart, a challenge author guide, CTFd and rCTF integration guides, AWS and Alibaba Cloud setup and teardown instructions, and an operator runbook for recovery and cost controls.

## Proposed GitHub workflow

- Keep `main` releasable. Use short-lived branches such as `feat/ctfd-adapter`, `fix/expiry-retry` and `docs/aws-setup`. Merge through reviewed pull requests with passing checks.
- Welcome external contributions with a license, `CONTRIBUTING.md`, a PR template and a private security reporting process. Run unit tests, linting and Terraform formatting and validation on pull requests without cloud credentials.
- Use Semantic Versioning and annotated tags such as `v0.1.0-rc.1` and `v0.1.0`. Publish GitHub Releases from reviewed commits with a changelog, compatibility matrix, migration notes and rollback instructions. Never move a published tag.
