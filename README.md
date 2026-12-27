# cloud-instancer

A Terraform-based CTF instancer for CTFd and rCTF. Give each team a temporary environment on AWS or Alibaba Cloud, with dynamic flags, automatic cleanup, and shared Kubernetes support for EKS and ACK.

[Quickstart](#try-it-locally) · [Challenge author guide](docs/challenge-authoring.md) · [Operator runbook](docs/operations.md) · [Contributing](CONTRIBUTING.md)

**Pre-release.** The local Terraform lifecycle and rCTF v2.1.6 provider round trip have passed. CTFd and cloud tests use simulated dependencies. Live validation remains open. See [project progress](PROGRESS.md) for evidence and limitations.

## Try it locally

Use Linux, Python 3.11+ and PyYAML 6. Run the demo from the repository root.

```sh
PYTHONPATH=src python3 -m instancer
```

Expect a `READY` view with a synthetic `.example.invalid` address followed by `released` for each platform. The demo works offline in a temporary directory. See the [local guide](docs/local.md) for installation and persistent test runs.

With Terraform 1.10 or newer in the 1.x series, run the [starter](examples/starter/) through an actual local apply and destroy. It uses the built-in provider, a synthetic dynamic flag, two example endpoints and temporary demonstration credentials.

```sh
PYTHONPATH=src python3 examples/starter/demo.py
PYTHONPATH=src python3 -m unittest discover -s tests -v
```

Install `.[ctfd,rctf]` to include Flask integration tests. The [contributor guide](CONTRIBUTING.md#local-checks) explains the optional upstream rCTF and JavaScript checks.

## Choose a deployment

Select a platform integration, then choose a workload and a matching cloud profile. Reuse the same Terraform workload across platforms when both can deliver its connection details.

| Platform | Player controls | Flag ownership |
| --- | --- | --- |
| [CTFd](docs/ctfd.md) | Team plugin with start, extend, stop, countdown and private details | The service generates a fresh flag for each instance and verifies it while ready. |
| [rCTF](docs/rctf.md) | Existing instance controls through the v2.1.6 Docker provider protocol | rCTF supplies and scores team flags. The adapter returns public endpoints in the configured order. |

| Example | Team resources | Shared infrastructure | Platform fit |
| --- | --- | --- | --- |
| [AWS sum](docs/aws.md) | Lambda function and HTTPS URL | S3 state, logging and execution role | CTFd or rCTF |
| [Alibaba parcel](docs/alibaba.md) | Private OSS object and expiring link | OSS buckets and TableStore locks | CTFd private details |
| [Kubernetes mirror](docs/kubernetes.md) | Namespace, quota, network policy, workload, Service, Ingress and flag Secret | AWS EKS or Alibaba ACK with a shared ingress controller | CTFd or rCTF |

Each service process owns one private runtime and one driver. It can serve both platforms with separate tokens. To run different cloud drivers, use separate runtimes. Start with the [operator runbook](docs/operations.md) before enabling cloud work.

## How an instance works

```mermaid
flowchart LR
    C[CTFd plugin] --> S[Lifecycle service]
    R[rCTF provider] --> S
    S <--> D[(SQLite)]
    S --> W[Worker]
    W --> T[Terraform]
    T --> A[AWS]
    T --> B[Alibaba Cloud]
    A --> E[Lambda or EKS]
    B --> K[OSS or ACK]
```

The first start reserves a generation for the event, platform, challenge and team. A repeat start returns the active instance. A worker applies the reviewed Terraform bundle, delivers the flag and checks readiness before exposing connection details. On stop or expiry, the worker withdraws endpoints and checks for leftover resources after teardown. Uncertain cleanup keeps the slot reserved for operator review.

Read the [configuration guide](docs/design.md), [platform contracts](docs/platforms.md) and [lifecycle and recovery guide](docs/lifecycle.md) for the details.

## Repository layout

| Path | Purpose |
| --- | --- |
| [Core](src/instancer/core/) | Reservations, workers, ownership, expiry and audit records |
| [Adapters](src/instancer/adapters/) and [integrations](integrations/) | Private HTTP interfaces, CTFd plugin and rCTF configuration |
| [Provisioning](src/instancer/provisioning/) | Offline executor, Terraform runner and cloud drivers |
| [Terraform](terraform/) | Separate operator and team roots for AWS, Alibaba Cloud and Kubernetes |
| [Examples](examples/) | Sample challenges, bindings and shared server entry point |
| [Tests](tests/) and [scripts](scripts/) | Lifecycle, interoperability, repository and operator checks |

The repository is named `cloud-instancer`. The Python distribution remains `ctf-instancer` and the import remains `instancer`.

## Project information

- [Context](CONTEXT.md) and [progress](PROGRESS.md) explain the reference projects and remaining validation.
- [Contributing](CONTRIBUTING.md) covers branches, pull requests and CI. Follow the [security policy](SECURITY.md) for sensitive reports.
- [Changelog](CHANGELOG.md) and [release guide](docs/releases.md) cover versioning, validation and rollback.

Released under the [MIT License](LICENSE).
