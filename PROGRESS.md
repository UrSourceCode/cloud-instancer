# cloud-instancer progress

**Unreleased**

The project supports two platform adapters and two cloud drivers. Organizers can reuse one challenge module across CTFd and rCTF when its connection details fit both platforms. The default demo runs offline. No live event or cloud deployment has been certified.

## What we carried forward

- **FireSale** informed the rCTF integration and delivery of a flag supplied by the competition platform.
- **The Ever Given** informed the AWS workflow, application setup, readiness checks and CTFd flag verification.
- **Neverland’s Cave** informed the separation of shared cluster infrastructure from short-lived team workloads. The same workload pattern now has examples for ACK and EKS.

The [project context](CONTEXT.md) records the original comparisons and design choices. The reusable examples use synthetic challenges.

## Completed work

| Step | Result | Where to look |
| --- | --- | --- |
| 1 | Local project layout, ignore rules and contribution guidance | [README](README.md), [Contributing](CONTRIBUTING.md) |
| 2 | Platform contracts, challenge and event configuration, lifecycle and state conventions | [Design](docs/design.md), [Contracts](docs/platforms.md) |
| 3 | SQLite reservations, generation ownership, quotas, asynchronous work, expiry, restart recovery and cleanup holds | [Lifecycle](docs/lifecycle.md), [Local demo](docs/local.md) |
| 4 | Terraform executor, AWS account checks, S3 state and locking, Lambda sum example | [AWS guide](docs/aws.md) |
| 4.5 | Reusable module catalog, pinned bundles, setup and cleanup hooks, flag selection and separate private credentials | [Author guide](docs/challenge-authoring.md), [Starter](examples/starter/) |
| 5 | Alibaba Cloud account checks, OSS state, TableStore locking and a private parcel example | [Alibaba guide](docs/alibaba.md) |
| 5.5 | EKS and ACK operator examples and a common per-generation workload with quotas, network policy, flags and cleanup checks | [Shared Kubernetes](docs/kubernetes.md) |
| 6 | CTFd team plugin, player controls, private API and generation-specific flag verification | [CTFd guide](docs/ctfd.md) |
| 7 | OtterSec rCTF v2.1.6 create, status, renew and stop requests, dynamic flags, ordered endpoints and shared launcher | [rCTF guide](docs/rctf.md), [Server](examples/server/) |
| 8 | Operator runbook, read-only status command, CI workflow, contributor templates, security policy, changelog and release checks | [Operations](docs/operations.md), [CI](.github/workflows/ci.yml), [Contributing](CONTRIBUTING.md), [Releases](docs/releases.md) |

## What works locally

The initial local verification run passed **99 Python tests** against both the source tree and the installed wheel, plus **2 JavaScript tests**. Terraform formatting and starter validation, documentation links, shell syntax, whitespace checks and the offline examples passed. The run used Python 3.12.3, Terraform 1.16.6 and Node 24.21.0. See the [rCTF guide](docs/rctf.md#verify-with-the-upstream-provider) for the optional upstream test prerequisites.

The [repository tests](tests/test_repository.py) checked release metadata in a temporary Git repository, status reporting, workflow permissions, pinned action references and issue forms. See [CI](.github/workflows/ci.yml) for checks that require external dependencies.

- The local runner exercised Terraform apply, setup, readiness, renewal, destroy and cleanup through the rCTF HTTP adapter. Tests also cover duplicate starts, ownership, expired flags, retries, restart recovery, missing state and leftover resources.
- The CTFd plugin was loaded into Flask with simulated CTFd models and session helpers. JavaScript tests used a simulated DOM. A full CTFd installation and browser session remain untested.
- The [rCTF harness](tests/rctf_provider.mjs) ran the v2.1.6 provider, flag generator and schemas from commit `364dc3b` with synthetic requests and an intercepted transport. It exercised two named provider configurations. Local Zod was 4.6.7, while the upstream lockfile pins 4.4.3. Repeat with locked dependencies and a running rCTF admin and player session in staging.
- The local suite now includes thirteen additional tests for the [IAM and EC2 check](docs/aws.md#optional-live-iam-and-ec2-check), bringing the total to 112 Python tests. They cover local provider mirrors, progress reporting, failure before apply, partial provisioning, teardown and independent cleanup checks.

## Hosted checks and cloud validation

[GitHub Actions](https://github.com/UrSourceCode/cloud-instancer/actions/workflows/ci.yml) passed the repository checks, Python 3.11 and 3.12 platform tests, and Terraform validation of the AWS, Alibaba Cloud and shared Kubernetes examples. The hosted rCTF harness uses Zod 4.4.3. Terraform tests use mock cloud providers. No cloud credentials are required for these checks.

The first live IAM and EC2 attempt stopped at the STS identity check before provisioning. Live health checks and removal of the instance and profile remain unverified. The [AWS guide](docs/aws.md#optional-live-iam-and-ec2-check) explains how to repeat the check and recover an interrupted run.

## Deployment decisions to review

- One service process owns each private runtime. Both platforms can share its quota and driver using separate service tokens. Use separate runtimes for different cloud drivers.
- CTFd checks a fresh flag for each ready generation. rCTF owns flag creation and scoring and may reuse a team’s flag across restarts.
- rCTF needs at least one public endpoint. Use the ACK mirror for Alibaba Cloud on rCTF. The private parcel requires the CTFd credentials view. A delayed rCTF stop or renewal can affect a replacement because the provider sends no generation ID.
- Shared clusters are intended for unprivileged workloads. Verify actual network policy enforcement and use dedicated environments where stronger isolation is needed.

## Before the first release

- Validate both platforms on both clouds in staging. Record tested versions, actual costs and cleanup results.
- Verify the required pull request checks and private reporting channel in the [repository settings](docs/releases.md#repository-settings).
- Review the release commit, version, annotated tag and release notes using the [release guide](docs/releases.md).
